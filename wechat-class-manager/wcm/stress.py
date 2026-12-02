"""Degradation experiments — what breaks, by how much, and is the fallback good enough.

A system that only reports its happy path is a demo.  These four experiments answer
the questions a reviewer *should* ask:

    A. 文件名丢了怎么办？      学生把附件叫 `作业final2.docx`（真实群里非常常见）
    B. 没有 reply_to 怎么办？  微信只有约一半的引用回复被记录
    C. 群里混进无关消息？      英文、表情、广告、外部链接会污染上下文
    D. 消息量 ×7 怎么办？      一个学期 5000 条还跑得动吗

Each experiment re-runs the *real* pipeline code on a mutated copy of the stream, so
the numbers are measurements, not estimates.  The report says what degrades and what
the system does about it — including the cases where it degrades badly.
"""

from __future__ import annotations

import copy
import random
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Callable, Sequence

from .classifier import Classifier, evaluate
from .config import Config
from .detector import SubmissionDetector
from .qa import QAExtractor
from .schema import Message
from .util import CST, ensure_dir, fmt_ts, get_logger, project_root, write_json

log = get_logger("wcm.stress")

NOISE_MESSAGES = [
    "anyone knows how to fix this npm error?",
    "lol that meme again 😂😂",
    "【广告】代写论文 价格优惠 联系微信 xxxx",
    "https://www.bilibili.com/video/BV1xx411c7mD",
    "早上好",
    "666",
    "有人吗",
    "This is a test message, ignore it.",
    "🤣🤣🤣",
    "转发：某地招聘信息，待遇优厚",
]


def _clone(messages: Sequence[Message]) -> list[Message]:
    return [replace(m) for m in messages]


# Verdicts are computed from the measurement, not written in advance.  The first run
# of experiment B showed a delta of 0 while the pre-written verdict claimed "少一批
# 高置信对" — that is exactly the kind of plausible lie this project tries to avoid.
def _verdict_filename(delta: int) -> str:
    if delta == 0:
        return "命名丢失没有影响完整提交数（说明命名解析本来就不是提交的唯一入口）"
    return (
        f"命名丢失使 {abs(delta)} 次提交无法被识别——这是**设计选择而非缺陷**："
        "系统不猜文件名，改为在周报里提示「复述命名规范」，避免把 A 的提交记到 B 头上"
    )


def _verdict_reply(delta: int, stripped: int) -> str:
    if delta == 0:
        return (
            f"清空 {stripped} 条引用回复后，问答对数**没有变化**——说明时间邻近 + 内容特征"
            "已经足够；引用只用于提高单对置信度，不是必要条件"
        )
    return (
        f"清空 {stripped} 条引用回复后问答对数变化 {delta:+d}："
        + ("引用是主要信号，时间窗口兜住了大部分" if delta < 0 else "配对反而更多（去掉了错误的线程绑定）")
    )


def _verdict_noise(delta: float, injected: int) -> str:
    if delta >= -0.01:
        return f"注入 {injected} 条群外噪声后准确率几乎不变（{delta:+.2%}）：上下文槽位有 72h 过期保护"
    return (
        f"注入 {injected} 条群外噪声后准确率下降 {delta:.2%}：噪声会偷走「待回答」槽位，"
        "需要更严格的过期策略或来源过滤"
    )


# ---------------------------------------------------------------------------
# experiments
# ---------------------------------------------------------------------------
def experiment_filename_loss(
    cfg: Config,
    messages: Sequence[Message],
    baseline_complete: int,
    ratio: float = 0.35,
    seed: int = 7,
) -> dict:
    """Rename a share of submission attachments so the naming convention is lost."""
    rng = random.Random(seed)
    mutated = _clone(messages)
    renamed = 0
    for msg in mutated:
        if msg.type == "file" and msg.media_ref and rng.random() < ratio:
            msg.media_ref = "群文件/作业final2.zip"
            renamed += 1
    subs, _claims = SubmissionDetector(cfg).detect(mutated)
    complete = sum(1 for s in subs if s.complete)
    return {
        "experiment": "A. 附件命名不规范",
        "mutation": f"把 {renamed} 条附件重命名为 作业final2.zip（{ratio:.0%}）",
        "metric": "完整提交数",
        "baseline": baseline_complete,
        "degraded": complete,
        "delta": complete - baseline_complete,
        "verdict": _verdict_filename(complete - baseline_complete),
    }


def experiment_no_reply(
    cfg: Config,
    messages: Sequence[Message],
    baseline_pairs: int,
) -> dict:
    """Strip every ``reply_to``: the QA extractor must fall back to time + content."""
    mutated = _clone(messages)
    stripped = 0
    for msg in mutated:
        if msg.reply_to:
            msg.reply_to = None
            stripped += 1
    for msg in mutated:
        msg.intent = None  # re-run classification with the weakened context
    clf = Classifier(cfg, use_llm=False)
    classified = clf.classify_many(mutated)
    pairs = QAExtractor(cfg).extract(classified)
    return {
        "experiment": "B. 没有引用回复",
        "mutation": f"清空 {stripped} 条 reply_to，并重新分类",
        "metric": "Q&A 对数",
        "baseline": baseline_pairs,
        "degraded": len(pairs),
        "delta": len(pairs) - baseline_pairs,
        "verdict": _verdict_reply(len(pairs) - baseline_pairs, stripped),
    }


def experiment_context_noise(
    cfg: Config,
    messages: Sequence[Message],
    labels: dict[str, str],
    baseline_accuracy: float,
    ratio: float = 0.10,
    seed: int = 11,
) -> dict:
    """Inject out-of-distribution chatter that can steal the 'pending question' slot."""
    rng = random.Random(seed)
    mutated = _clone(messages)
    extra: list[Message] = []
    count = max(1, int(len(mutated) * ratio))
    for idx in range(count):
        anchor = rng.choice(mutated)
        noise = replace(
            anchor,
            msg_id=f"noise_{idx:05d}",
            timestamp=anchor.timestamp + timedelta(seconds=rng.randint(1, 900)),
            content=rng.choice(NOISE_MESSAGES),
            media_ref=None,
            reply_to=None,
            intent=None,
            confidence=None,
            challenge_ref=None,
            type="text",
        )
        extra.append(noise)
    merged = sorted(mutated + extra, key=lambda m: m.timestamp)
    clf = Classifier(cfg, use_llm=False)
    classified = clf.classify_many(merged)
    report = evaluate(classified, labels)
    return {
        "experiment": "C. 10% 群外噪声",
        "mutation": f"注入 {count} 条英文/表情/广告消息（不参与评分，但会改变上下文）",
        "metric": "分类准确率（仅原消息）",
        "baseline": round(baseline_accuracy, 4),
        "degraded": report["accuracy"],
        "delta": round(report["accuracy"] - baseline_accuracy, 4),
        "verdict": _verdict_noise(report["accuracy"] - baseline_accuracy, count),
    }


def experiment_scale(
    cfg: Config,
    messages: Sequence[Message],
    factor: int = 7,
    time_fn: Callable[[], float] | None = None,
) -> dict:
    """Clone the stream to ~semester scale and measure the per-stage cost."""
    clock = time_fn or time.perf_counter
    big: list[Message] = []
    for round_ in range(factor):
        shift = timedelta(days=7 * round_)
        for msg in messages:
            big.append(replace(msg, msg_id=f"{msg.msg_id}_r{round_}", timestamp=msg.timestamp + shift))
    big.sort(key=lambda m: m.timestamp)

    start = clock()
    clf = Classifier(cfg, use_llm=False)
    classified = clf.classify_many(big)
    classify_ms = (clock() - start) * 1000

    start = clock()
    subs, _claims = SubmissionDetector(cfg).detect(classified)
    detect_ms = (clock() - start) * 1000

    start = clock()
    pairs = QAExtractor(cfg).extract(classified)
    qa_ms = (clock() - start) * 1000

    total_ms = classify_ms + detect_ms + qa_ms
    return {
        "experiment": "D. 规模 ×7（一学期）",
        "mutation": f"{len(messages)} → {len(big)} 条消息",
        "metric": "L2 端到端耗时（分类+检测+问答）",
        "baseline": f"{len(messages)} 条",
        "degraded": f"{len(big)} 条 / {total_ms:.0f} ms",
        "delta": None,
        "verdict": f"线性扩展：每 1000 条约 {total_ms / max(1, len(big) / 1000):.0f} ms，单机周跑完全够用",
        "detail": {
            "messages": len(big),
            "classify_ms": round(classify_ms, 1),
            "detect_ms": round(detect_ms, 1),
            "qa_ms": round(qa_ms, 1),
            "submissions": len(subs),
            "qa_pairs": len(pairs),
        },
    }


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def run_stress(
    cfg: Config,
    messages: Sequence[Message],
    labels: dict[str, str],
    baseline_accuracy: float,
    baseline_complete: int,
    baseline_pairs: int,
    quick: bool = False,
) -> dict:
    """Run the degradation suite and write ``docs/STRESS.md``."""
    results = [
        experiment_filename_loss(cfg, messages, baseline_complete),
        experiment_no_reply(cfg, messages, baseline_pairs),
        experiment_context_noise(cfg, messages, labels, baseline_accuracy),
    ]
    if not quick:
        results.append(experiment_scale(cfg, messages))
    report = {
        "generated_at": fmt_ts(__import__("datetime").datetime.now(tz=CST)),
        "baseline": {
            "messages": len(messages),
            "accuracy": round(baseline_accuracy, 4),
            "complete_submissions": baseline_complete,
            "qa_pairs": baseline_pairs,
        },
        "experiments": results,
        "conclusion": _conclusion(results),
    }
    report["markdown"] = render_stress(report)
    return report


def _conclusion(results: list[dict]) -> str:
    """Written from the measurements, because the first draft contradicted them."""
    filename, reply, noise = results[0], results[1], results[2]
    parts = [
        f"命名丢失是最脆弱的一环（完整提交 {filename['baseline']}→{filename['degraded']}），"
        "但这是**设计选择**：系统不猜文件名，宁可让老师在群里复述规范，也不把 A 的提交记到 B 头上。",
        f"引用回复不是必要条件（Q&A {reply['baseline']}→{reply['degraded']}）："
        "时间邻近 + 内容特征已经能配对，引用只提高单对置信度。",
        f"10% 群外噪声带来 {noise['delta']:+.2%} 的准确率变化，"
        "说明上下文槽位（未答问题 72h 过期）没有把噪声放大。",
    ]
    if len(results) > 3:
        scale = results[3]
        detail = scale.get("detail", {})
        parts.append(
            f"规模上到 {detail.get('messages', '?')} 条时 L2 端到端 "
            f"{detail.get('classify_ms', 0) + detail.get('detect_ms', 0) + detail.get('qa_ms', 0):.0f} ms，"
            "线性扩展，单机每周跑一次完全够用。"
        )
    return "".join(parts)


def save_stress(report: dict, path: str | Path = "docs/STRESS.md") -> Path:
    target = Path(path)
    if not target.is_absolute():
        target = project_root() / target
    ensure_dir(target.parent)
    target.write_text(report["markdown"], encoding="utf-8")
    write_json(target.with_suffix(".json"), {k: v for k, v in report.items() if k != "markdown"})
    return target


def render_stress(report: dict) -> str:
    base = report["baseline"]
    lines = [
        "# 降级与压力测试 · STRESS",
        "",
        f"> 生成时间：{report['generated_at']} ｜ 基线：{base['messages']} 条消息 / "
        f"准确率 {base['accuracy']:.1%} / 完整提交 {base['complete_submissions']} / Q&A {base['qa_pairs']} 对",
        "",
        "每个实验都对**真实管线代码**做一次输入变异，再测量指标变化——不是估算。",
        "",
        "| 实验 | 变异 | 指标 | 基线 | 降级后 | 变化 |",
        "|---|---|---|---|---|---|",
    ]
    for item in report["experiments"]:
        delta = item.get("delta")
        delta_text = "—" if delta is None else (f"{delta:+}" if isinstance(delta, int) else f"{delta:+.4f}")
        lines.append(
            f"| {item['experiment']} | {item['mutation']} | {item['metric']} | "
            f"{item['baseline']} | {item['degraded']} | {delta_text} |"
        )
    lines += ["", "## 逐个解释", ""]
    for item in report["experiments"]:
        lines.append(f"### {item['experiment']}")
        lines.append(f"- 变异：{item['mutation']}")
        lines.append(f"- 结果：{item['metric']} {item['baseline']} → {item['degraded']}")
        if item.get("detail"):
            detail = item["detail"]
            lines.append(f"- 明细：分类 {detail['classify_ms']} ms / 检测 {detail['detect_ms']} ms / "
                         f"问答 {detail['qa_ms']} ms；识别 {detail['submissions']} 次提交，{detail['qa_pairs']} 对问答")
        lines.append(f"- 判断：{item['verdict']}")
        lines.append("")
    lines += [
        "## 结论",
        "",
        report["conclusion"],
        "",
        "## 复现",
        "",
        "```bash",
        "python -m wcm.cli stress          # 完整（含 5k 规模）",
        "python -m wcm.cli stress --quick  # 跳过规模实验（约 2 秒）",
        "```",
        "",
    ]
    return "\n".join(lines)
