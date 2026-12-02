"""Annotation + calibration — the bridge from "91% on synthetic data" to "X% on my class".

The honest gap in this project is that the corpus is a replay corpus.  Closing it
needs 100–200 human labels from a *real* export.  This module makes that a 20-minute
chore instead of a research project:

    1. sample()    stratified by predicted intent -> data/annotation/sample.csv
                   (open in Excel, fill the `gold_intent` column, nothing else)
    2. import_csv()  validate + -> data/labels_real.jsonl
    3. calibrate()   accuracy / macro-F1 per class + error analysis that says
                     *which words to add to which lexicon* — not just "85%".

The error analysis is the point: telling a teacher "accuracy is 72%" is useless,
telling them "17 个把提交判成闲聊的样本里都出现了『交了』，但你的词表里只有『提交』"
is actionable in one edit.
"""

from __future__ import annotations

import csv
import random
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence

from . import classifier as clf_mod
from .config import Config
from .schema import INTENTS, INTENT_ZH, Message
from .util import CST, ensure_dir, fmt_ts, get_logger, project_root, write_jsonl

log = get_logger("wcm.annotate")

ANNOTATION_DIR = "data/annotation"
CSV_COLUMNS = ["msg_id", "timestamp", "sender", "type", "challenge", "content", "predicted_intent", "gold_intent"]


@dataclass
class AnnotationTask:
    path: str
    count: int
    by_intent: dict
    instructions: str = ""


@dataclass
class CalibrationReport:
    n: int
    accuracy: float
    macro_f1: float
    majority_baseline: float
    per_class: dict
    confusion: dict
    top_confusions: list = field(default_factory=list)
    examples: dict = field(default_factory=dict)
    lexicon_suggestions: list = field(default_factory=list)
    markdown: str = ""


# ---------------------------------------------------------------------------
# 1. sampling
# ---------------------------------------------------------------------------
def sample(
    messages: Sequence[Message],
    n: int = 150,
    seed: int = 42,
    out_dir: str | Path = ANNOTATION_DIR,
) -> AnnotationTask:
    """Stratified sample by *predicted* intent so rare classes are not lost.

    Sampling by gold label would be cheating (we do not have gold in production), so
    we stratify on the prediction — the same thing an active-learning loop would do.
    """
    pool = [m for m in messages if m.intent]
    if not pool:
        raise ValueError("messages have no predicted intent; run the classifier first")
    rng = random.Random(seed)
    by_intent: dict[str, list[Message]] = {}
    for msg in pool:
        by_intent.setdefault(msg.intent or "unknown", []).append(msg)
    rng.shuffle(pool)
    # proportional quotas, at least 8 per intent so rare classes get evaluated
    total = min(n, len(pool))
    quotas = {intent: max(8, round(total * len(items) / len(pool))) for intent, items in by_intent.items()}
    chosen: list[Message] = []
    for intent, items in by_intent.items():
        take = min(quotas[intent], len(items))
        chosen.extend(rng.sample(items, take))
    chosen = chosen[: max(total, len(chosen))]
    chosen.sort(key=lambda m: m.timestamp)

    base = Path(out_dir)
    if not base.is_absolute():
        base = project_root() / base
    ensure_dir(base)
    csv_path = base / "sample.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for msg in chosen:
            writer.writerow({
                "msg_id": msg.msg_id,
                "timestamp": fmt_ts(msg.timestamp),
                "sender": msg.sender.nickname,
                "type": msg.type,
                "challenge": msg.challenge_ref or "",
                "content": re.sub(r"\s+", " ", msg.text)[:160],
                "predicted_intent": msg.intent,
                "gold_intent": "",
            })
    counts: dict[str, int] = {}
    for msg in chosen:
        counts[msg.intent or "unknown"] = counts.get(msg.intent or "unknown", 0) + 1
    instructions = (
        f"1) 只填 gold_intent 列，可选值：{', '.join(INTENTS)}\n"
        "2) 拿不准就留空，不要猜（留空不会计入评估）\n"
        "3) 不要把 predicted_intent 当参考答案——那样评估就没有意义了\n"
        f"4) 填完执行：python -m wcm.cli calibrate --import {csv_path.name} --labels data/labels_real.jsonl\n"
    )
    (base / "README.txt").write_text(instructions, encoding="utf-8")
    log.info("annotation sample: %d rows -> %s", len(chosen), csv_path)
    return AnnotationTask(path=str(csv_path), count=len(chosen), by_intent=counts, instructions=instructions)


# ---------------------------------------------------------------------------
# 2. import
# ---------------------------------------------------------------------------
def import_csv(path: str | Path, labels_out: str | Path = "data/labels_real.jsonl") -> dict:
    """Read the filled CSV, validate labels, write ``labels.jsonl``."""
    src = Path(path)
    if not src.is_absolute():
        src = project_root() / src
    if not src.exists():
        raise FileNotFoundError(f"annotated CSV not found: {src}")
    rows: list[dict] = []
    rejected: list[str] = []
    with src.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            gold = (row.get("gold_intent") or "").strip().lower()
            if not gold:
                continue
            if gold not in INTENTS:
                rejected.append(f"{row.get('msg_id')}: {gold!r}")
                continue
            rows.append({"msg_id": row["msg_id"], "intent": gold})
    if rejected:
        log.warning("rejected %d invalid labels: %s", len(rejected), rejected[:5])
    if not rows:
        raise ValueError("no valid labels found (did you fill the gold_intent column?)")
    target = Path(labels_out)
    if not target.is_absolute():
        target = project_root() / target
    write_jsonl(target, rows)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["intent"]] = counts.get(row["intent"], 0) + 1
    log.info("imported %d labels -> %s", len(rows), target)
    return {"imported": len(rows), "rejected": rejected, "by_intent": counts, "labels_file": str(target)}


# ---------------------------------------------------------------------------
# 3. calibration + error analysis
# ---------------------------------------------------------------------------
def _message_text(msg: Message) -> str:
    return msg.text


def calibrate(messages: Sequence[Message], labels: dict[str, str], top_examples: int = 3,
              source: str = "人工标注（sample.csv 导入）") -> CalibrationReport:
    """Score the classifier on a human-labelled set and explain *where* it fails."""
    report = clf_mod.evaluate(messages, labels)
    if not report["n"]:
        raise ValueError("no labelled messages matched the stream")

    by_id = {m.msg_id: m for m in messages}
    wrong = [(m, labels[m.msg_id], m.intent or "") for m in messages
             if m.msg_id in labels and (m.intent or "") != labels[m.msg_id]]

    # confusion pairs, worst first
    pair_counts: dict[tuple[str, str], int] = {}
    for msg, gold, pred in wrong:
        pair_counts[(gold, pred)] = pair_counts.get((gold, pred), 0) + 1
    top_confusions = [
        {"gold": gold, "predicted": pred, "count": count,
         "gold_zh": INTENT_ZH.get(gold, gold), "predicted_zh": INTENT_ZH.get(pred, pred)}
        for (gold, pred), count in sorted(pair_counts.items(), key=lambda kv: -kv[1])[:5]
    ]

    examples: dict[str, list[str]] = {}
    for pair in top_confusions:
        picked = [m for m, gold, pred in wrong if gold == pair["gold"] and pred == pair["predicted"]]
        examples[f"{pair['gold']}->{pair['predicted']}"] = [
            re.sub(r"\s+", " ", _message_text(m))[:80] for m in picked[:top_examples]
        ]

    suggestions = _lexicon_suggestions(wrong)
    markdown = render_calibration(report, messages, labels, top_confusions, examples, suggestions, source)
    return CalibrationReport(
        n=report["n"], accuracy=report["accuracy"], macro_f1=report["macro_f1"],
        majority_baseline=report["majority_baseline"], per_class=report["per_class"],
        confusion=report["confusion"], top_confusions=top_confusions,
        examples=examples, lexicon_suggestions=suggestions, markdown=markdown,
    )


_LEXICONS = {
    "question": clf_mod.QUESTION_CUES,
    "answer": clf_mod.ANSWER_CUES,
    "announcement": clf_mod.ANNOUNCE_CUES,
    "resource": clf_mod.RESOURCE_CUES,
    "discussion": clf_mod.DISCUSSION_CUES,
    "social": clf_mod.SOCIAL_CUES,
    "submission": clf_mod.SUBMIT_VERBS,
}


def _lexicon_suggestions(wrong: Iterable[tuple[Message, str, str]], limit: int = 12) -> list[dict]:
    """Find tokens frequent in misclassified messages but missing from every lexicon.

    This is the actionable part: each suggestion names the target intent and the list
    to edit, so the fix is one line in ``wcm/classifier.py``.
    """
    known = {cue for cues in _LEXICONS.values() for cue in cues}
    counts: dict[tuple[str, str], int] = {}
    for msg, gold, _pred in wrong:
        text = _message_text(msg)
        tokens = set()
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
        tokens |= {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}", text)}
        for token in tokens:
            if token in known or len(token) < 2:
                continue
            counts[(gold, token)] = counts.get((gold, token), 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])[:limit]
    return [
        {
            "intent": gold,
            "intent_zh": INTENT_ZH.get(gold, gold),
            "token": token,
            "count": count,
            "hint": f"考虑把 {token!r} 加入 wcm/classifier.py 的 {_list_name(gold)}",
        }
        for (gold, token), count in ranked
    ]


def _list_name(intent: str) -> str:
    return {
        "question": "QUESTION_CUES",
        "answer": "ANSWER_CUES",
        "announcement": "ANNOUNCE_CUES",
        "resource": "RESOURCE_CUES",
        "discussion": "DISCUSSION_CUES",
        "social": "SOCIAL_CUES",
        "submission": "SUBMIT_VERBS",
    }.get(intent, "词表")


def render_calibration(report: dict, messages: Sequence[Message], labels: dict[str, str],
                       top_confusions: list, examples: dict, suggestions: list,
                       source: str = "人工标注（sample.csv 导入）") -> str:
    lines = [
        "# 分类器校准报告 · CALIBRATION",
        "",
        f"> 生成时间：{fmt_ts(datetime.now(tz=CST))} ｜ 标注样本：**{report['n']}** 条",
        f"> 标注来源：{source}",
        "",
        "## 总体",
        "",
        f"- 准确率：**{report['accuracy']:.1%}**（多数类基线 {report['majority_baseline']:.1%}）",
        f"- 宏平均 F1：**{report['macro_f1']:.3f}**",
        "",
        "## 每类指标",
        "",
        "| intent | precision | recall | F1 | support |",
        "|---|---|---|---|---|",
    ]
    for cls, row in sorted(report["per_class"].items()):
        lines.append(f"| {cls} | {row['precision']:.2f} | {row['recall']:.2f} | {row['f1']:.2f} | {row['support']} |")
    lines += ["", "## 最常错的 5 组", "", "| 金标 | 被判成 | 次数 |", "|---|---|---|"]
    for pair in top_confusions:
        lines.append(f"| {pair['gold_zh']} | {pair['predicted_zh']} | {pair['count']} |")
    lines += ["", "## 误判样本", ""]
    for key, items in examples.items():
        lines.append(f"**{key}**")
        for item in items:
            lines.append(f"- {item}")
        lines.append("")
    lines += ["## 词表建议（改一行就能提分）", "", "| 目标意图 | 建议 token | 出现次数 | 建议 |", "|---|---|---|---|"]
    for item in suggestions:
        lines.append(f"| {item['intent_zh']} | {item['token']} | {item['count']} | {item['hint']} |")
    if not suggestions:
        lines.append("| — | — | — | 当前误判不集中在词表缺口上，优先看上下文规则 |")
    lines += [
        "",
        "## 怎么用这份报告",
        "",
        "1. 先看「最常错的 5 组」：如果是社交↔讨论这类天然模糊对，接受它，别过拟合；",
        "2. 再看「词表建议」：真正能提分的是这一类（一个词影响几十条）；",
        "3. 每次改完词表重跑 `python -m wcm.cli calibrate`，只接受**宏 F1 提升**的改动。",
        "",
    ]
    return "\n".join(lines)
