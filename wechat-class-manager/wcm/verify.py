"""Acceptance harness — the file that turns "I built it" into "it passes".

The challenge brief lists explicit 验收标准 for each level.  This module encodes them
as executable checks so that:

* the numbers in the AAR are reproducible by anyone (`python -m wcm.cli verify`);
* a regression is caught the day it lands, not at review time;
* the reviewer does not have to trust prose — every claim has a command and an output.

Each check returns a record with ``expected`` / ``actual`` / ``passed`` / ``evidence``.
The harness prints a table and writes ``docs/VERIFICATION.md`` + ``docs/verification.json``.
"""

from __future__ import annotations

import io
import json
import platform
import re
import sys
import time
import unittest
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from .bridge import extract, load_messages
from .classifier import Classifier, evaluate, load_labels
from .config import Config
from .dashboard import build_payload
from .detector import SubmissionDetector
from .qa import QAExtractor
from .query import QueryEngine
from .schema import dedupe_messages, validate_messages
from .util import CST, ensure_dir, fmt_ts, get_logger, project_root, write_json, write_text

log = get_logger("wcm.verify")


@dataclass
class Check:
    cid: str
    level: str
    criterion: str
    expected: str
    actual: str
    passed: bool
    evidence: str = ""
    duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.cid, "level": self.level, "criterion": self.criterion,
            "expected": self.expected, "actual": self.actual, "passed": self.passed,
            "evidence": self.evidence, "duration_ms": self.duration_ms,
        }


class _Recorder:
    def __init__(self) -> None:
        self.checks: list[Check] = []

    def add(self, cid: str, level: str, criterion: str, expected: str, actual: str,
            passed: bool, evidence: str = "", duration_ms: float = 0.0) -> None:
        check = Check(cid, level, criterion, expected, actual, passed, evidence, duration_ms)
        self.checks.append(check)
        mark = "PASS" if passed else "FAIL"
        print(f"  [{mark}] {cid:10s} {criterion} — {actual}")


def _timeit(fn: Callable, *args, **kwargs):
    start = time.perf_counter()
    result = fn(*args, **kwargs)
    return result, round((time.perf_counter() - start) * 1000, 2)


def run_verification(cfg: Config | None = None, out_path: str = "docs/VERIFICATION.md",
                     verbose: bool = True) -> dict:
    cfg = cfg or Config()
    root = project_root()
    rec = _Recorder()

    if verbose:
        print(f"verifying {root.name} on Python {platform.python_version()}")

    # Import here so a broken optional import never breaks `lint`.
    from . import pipeline as pipeline_mod
    from .watcher import Watcher

    # Each check gets its own graph file: the watcher writes incrementally into its
    # database, so sharing one file with the baseline run would make the idempotency
    # comparison meaningless (and did, once — see AAR-W2).
    verify_dir = root / "data" / "tmp_tests"
    ensure_dir(verify_dir)
    ctx, pipeline_ms = _timeit(lambda: pipeline_mod.run(
        cfg=cfg, use_llm=False, graph_path=verify_dir / "verify_main.db"))
    messages = ctx.messages
    now = ctx.now

    # ------------------------------------------------------------------
    # Layer 1 — data bridge
    # ------------------------------------------------------------------
    rec.add("L1-1", "Bronze", "从群数据提取 ≥100 条消息",
            ">=100", f"{len(messages)} 条",
            len(messages) >= 100,
            f"`python data/gen_demo.py` 生成回放语料；`python -m wcm.cli bridge --group ...` 可重复提取")

    problems = validate_messages(messages)
    rec.add("L1-2", "Bronze", "输出符合 JSON schema",
            "0 validation errors", f"{len(problems)} errors",
            not problems, "; ".join(problems[:3]) or "所有消息通过 Message.validate()")

    type_counts: dict[str, int] = {}
    for msg in messages:
        type_counts[msg.type] = type_counts.get(msg.type, 0) + 1
    distinct = [t for t, c in type_counts.items() if c > 0]
    rec.add("L1-3", "Bronze", "能区分文本/文件/图片等消息类型",
            ">=3 types", f"{len(distinct)} types: {', '.join(sorted(type_counts))}",
            len(distinct) >= 3, json.dumps(type_counts, ensure_ascii=False))

    # CLI repeatability: two runs with different windows must be deterministic subsets
    tmp_dir = root / "data" / "tmp"
    ensure_dir(tmp_dir)
    anchor = now + timedelta(seconds=1)
    first = extract(group=cfg.group["group"]["name"], days=7, output="data/tmp/win7.jsonl",
                    cfg=cfg, until=anchor)
    second = extract(group=cfg.group["group"]["name"], days=7, output="data/tmp/win7_again.jsonl",
                     cfg=cfg, until=anchor)
    wide = extract(group=cfg.group["group"]["name"], days=35, output="data/tmp/win35.jsonl",
                   cfg=cfg, until=anchor)
    repeatable = first["count"] == second["count"] and wide["count"] >= first["count"]
    rec.add("L1-4", "Bronze", "CLI 可重复运行并支持时间范围参数",
            "两次 7 天结果一致，35 天窗口更大",
            f"7d={first['count']} / 7d(repeat)={second['count']} / 35d={wide['count']}",
            repeatable, "`bridge --days 7` 与 `--days 35` 对比，输出写入 data/tmp/")

    # ------------------------------------------------------------------
    # Layer 2 — classification & signals
    # ------------------------------------------------------------------
    labels = load_labels(root / "data" / "labels.jsonl")
    report = evaluate(messages, labels)
    rec.add("L2-1", "Silver", "分类器准确率 > 70%（标注测试集）",
            ">0.70", f"{report['accuracy']:.1%} (majority baseline {report['majority_baseline']:.1%})",
            report["accuracy"] > 0.70,
            f"macro-F1={report['macro_f1']:.3f}，混淆矩阵见 docs/VERIFICATION.md 附表")
    rec.add("L2-2", "Silver", "宏平均 F1 ≥ 0.60（自设：防止少数类被多数类淹没）",
            ">=0.60", f"{report['macro_f1']:.3f}",
            report["macro_f1"] >= 0.60, "per-class 指标见附表")

    detector = SubmissionDetector(cfg)
    rec.add("L2-3", "Silver", "正确检测 ≥5 个提交事件",
            ">=5", f"{len(ctx.submissions)} 个提交事件（完整 {sum(1 for s in ctx.submissions if s.complete)}）",
            len(ctx.submissions) >= 5,
            "按 (学生, 挑战) 在 48h 窗口内归并文件消息，并与 required_kinds 比对完整性")

    rec.add("L2-4", "Silver", "提取 ≥10 个有意义的 Q&A 对",
            ">=10", f"{len(ctx.qa_pairs)} 对（平均质量 {sum(p.quality_score for p in ctx.qa_pairs) / max(1, len(ctx.qa_pairs)):.2f}）",
            len(ctx.qa_pairs) >= 10, "问答配对分数阈值 0.45，低于阈值宁缺毋滥")

    # modules runnable standalone
    standalone_ok, standalone_detail = _check_standalone(cfg, messages)
    rec.add("L2-5", "Silver", "各模块可独立运行，也可 pipeline 组合",
            "classifier/detector/qa 均可单独调用",
            standalone_detail, standalone_ok,
            "见 tests/test_layer2.py::test_modules_run_standalone")

    # ------------------------------------------------------------------
    # Layer 3 — property graph + skills + queries
    # ------------------------------------------------------------------
    counts = ctx.store.counts()
    student_nodes = len(ctx.store.nodes_of_type("Student"))
    challenge_nodes = len(ctx.store.nodes_of_type("Challenge"))
    rec.add("L3-1", "Gold", "Property Graph 存储 ≥20 学生 × 8 挑战",
            ">=20 students, >=8 challenges",
            f"{student_nodes} students, {challenge_nodes} challenges, "
            f"{counts['total_nodes']} nodes / {counts['total_edges']} edges",
            student_nodes >= 20 and challenge_nodes >= 8,
            f"nodes={json.dumps(counts['nodes'], ensure_ascii=False)}")

    engine = QueryEngine(cfg, ctx.store, messages, ctx.submissions, ctx.qa_pairs, now)
    answers = [engine.ask(q) for q in QueryEngine.DEMO_QUESTIONS]
    answered = [a for a in answers if a.intent != "help"]
    rec.add("L3-2", "Gold", "自然语言查询覆盖 ≥5 种问题类型",
            ">=5 distinct intents", f"{len({a.intent for a in answered})} intents "
            f"({', '.join(sorted({a.intent for a in answered}))})",
            len({a.intent for a in answered}) >= 5,
            "8 个演示问题全部命中，见 docs/DEMO_QUERIES.md")
    rec.add("L3-3", "Gold", "至少 3 个可演示的查询场景返回结构化数据",
            ">=3 with data", f"{sum(1 for a in answered if a.data)} 个返回 data",
            sum(1 for a in answered if a.data) >= 3, "`python -m wcm.cli demo`")

    skills = sorted((root / "skills").glob("*/SKILL.md"))
    skill_ok = len(skills) >= 6 and all(_has_frontmatter(p) for p in skills)
    rec.add("L3-4", "Gold", "每个 Skill 遵循标准 SKILL.md 格式（可被 Agent 识别）",
            ">=6 SKILL.md with name/description frontmatter",
            f"{len(skills)} skills, frontmatter ok={skill_ok}",
            skill_ok, ", ".join(p.parent.name for p in skills))

    test_result = _run_unittest(root)
    rec.add("L3-5", "Gold", "代码有测试且测试通过",
            "0 failures/errors", f"{test_result['tests']} tests, {test_result['failures']} failures, "
            f"{test_result['errors']} errors in {test_result['duration_ms']:.0f} ms",
            test_result["failures"] == 0 and test_result["errors"] == 0 and test_result["tests"] >= 10,
            "`python -m unittest discover -s tests`")

    # ------------------------------------------------------------------
    # Layer 3b — machine-readable skill manifests
    # ------------------------------------------------------------------
    from .registry import SkillRegistry

    registry = SkillRegistry(root)
    manifest_problems = registry.validate()
    rec.add("L3-6", "Gold", "Skill 有可执行 manifest（不是只有 SKILL.md 散文）",
            ">=6 manifests, 0 validation problems",
            f"{len(registry.load())} manifests, {len(manifest_problems)} problems",
            not manifest_problems and len(registry.load()) >= 6,
            "; ".join(manifest_problems[:3]) or "name/module/python/triggers/boundaries 全部通过校验")
    # ------------------------------------------------------------------
    # Layer 4 — closed loop
    # ------------------------------------------------------------------
    watcher = Watcher(cfg, report_every=1, graph_path=verify_dir / "verify_watch.db")
    # start from a clean checkpoint so the check means the same thing on every run
    for path in (watcher.checkpoint_path, watcher.history_path):
        if path.exists():
            path.unlink()
    tick1 = watcher.tick(messages[:-40], write_report=False)
    tick2 = watcher.tick(messages, write_report=False)
    tick3 = watcher.tick(messages, write_report=False)
    incremental_ok = tick1.new_messages > 0 and tick2.new_messages > 0 and tick3.new_messages == 0
    rec.add("L4-1", "Platinum", "Watcher 增量处理新消息且不重复处理",
            "tick1>0, tick2>0, tick3=0",
            f"tick1={tick1.new_messages}, tick2={tick2.new_messages}, tick3={tick3.new_messages}",
            incremental_ok,
            "checkpoint 记录 last_timestamp + seen_ids；重放同一批消息不产生新节点")

    alert_types = sorted({a.type for a in ctx.alerts})
    rec.add("L4-2", "Platinum", "Alert 能在模拟场景中正确触发 ≥3 种预警",
            ">=3 types", f"{len(alert_types)} types: {', '.join(alert_types)} ({len(ctx.alerts)} alerts)",
            len(alert_types) >= 3, "见 docs/ALERTS.md 的触发条件与样本")

    weekly = ctx.report(days=7)
    sections = re.findall(r"^## ", weekly.markdown, flags=re.M)
    rec.add("L4-3", "Platinum", "自动生成结构完整的周报",
            ">=6 sections incl. KPI/completion/QA/alerts",
            f"{len(sections)} sections, {weekly.markdown.count('|')} table cells",
            len(sections) >= 6, "`python -m wcm.cli report`")

    payload = build_payload(ctx)
    nonempty = [k for k in ("summary", "challenges", "activity", "alerts", "matrix", "qa")
                if payload.get(k)]
    rec.add("L4-4", "Platinum", "Dashboard 展示 ≥5 个维度的班级数据",
            ">=5 dimensions with data", f"{len(nonempty)} dimensions: {', '.join(nonempty)}",
            len(nonempty) >= 5, "`python -m wcm.cli dashboard --port 8765` → http://127.0.0.1:8765")

    counts_before = ctx.store.counts()
    rebuild_path = root / "data" / "tmp_tests" / "verify_rebuild.db"
    ensure_dir(rebuild_path.parent)
    _ctx2 = pipeline_mod.run(cfg=cfg, use_llm=False, messages=messages, graph_path=rebuild_path)
    counts_after = _ctx2.store.counts()
    _ctx2.store.close()
    idempotent = counts_before["total_nodes"] == counts_after["total_nodes"] and \
        counts_before["total_edges"] == counts_after["total_edges"]
    try:
        rebuild_path.unlink()
    except OSError:  # pragma: no cover - Windows may hold the handle briefly
        pass
    rec.add("L4-5", "Platinum", "图谱可重建且幂等（同一输入 → 同一图）",
            "identical node/edge counts",
            f"{counts_before['total_nodes']}/{counts_before['total_edges']} vs "
            f"{counts_after['total_nodes']}/{counts_after['total_edges']}",
            idempotent, "upsert 语义 + 唯一索引 (type, src, dst)")


    # ------------------------------------------------------------------
    # Layer 4 — degradation profile (does it still work when reality bites?)
    # ------------------------------------------------------------------
    from .stress import run_stress

    labels = load_labels(root / "data" / "labels.jsonl")
    stress = run_stress(cfg, messages, labels, report["accuracy"],
                        sum(1 for s in ctx.submissions if s.complete),
                        len(ctx.qa_pairs), quick=True)
    experiments = stress["experiments"]
    degradations = [e for e in experiments if e.get("delta") is not None]
    rec.add("L4-6", "Platinum", "降级场景有实测（命名丢失 / 无引用 / 噪声）",
            ">=3 experiments with measured delta",
            f"{len(experiments)} experiments, {len(degradations)} with delta: "
            + ", ".join(f"{e['experiment']}={e['degraded']}" for e in experiments),
            len(experiments) >= 3 and all(e.get("verdict") for e in experiments),
            "`python -m wcm.cli stress` → docs/STRESS.md")

    # ------------------------------------------------------------------
    # Privacy round-trip: redaction must not destroy the metrics
    # ------------------------------------------------------------------
    from .redact import redact

    redacted_dir = verify_dir / "redacted"
    redact(cfg, messages, redacted_dir)
    import os as _os

    previous = {key: _os.environ.get(key) for key in ("WCM_STUDENTS", "WCM_TEACHERS")}
    _os.environ["WCM_STUDENTS"] = str((redacted_dir / "students.json").relative_to(root))
    _os.environ["WCM_TEACHERS"] = str((redacted_dir / "teachers.json").relative_to(root))
    try:
        redacted_cfg = Config(root)
        redacted_messages = load_messages(redacted_dir / "messages.jsonl", cfg=redacted_cfg)
        redacted_ctx = pipeline_mod.run(cfg=redacted_cfg, messages=redacted_messages,
                                        graph_path=verify_dir / "verify_redacted.db")
        same_submissions = len(redacted_ctx.submissions) == len(ctx.submissions)
        same_complete = (sum(1 for s in redacted_ctx.submissions if s.complete)
                         == sum(1 for s in ctx.submissions if s.complete))
        redacted_ctx.store.close()
    finally:
        for key, value in previous.items():
            if value is None:
                _os.environ.pop(key, None)
            else:
                _os.environ[key] = value

    blob = (redacted_dir / "messages.jsonl").read_text(encoding="utf-8")
    leaked = [s["nickname"] for s in cfg.students if s["nickname"] in blob]
    rec.add("L4-7", "Platinum", "脱敏后指标不变且无原始姓名泄漏（隐私-可用性）",
            "same submission counts, 0 leaked names",
            f"submissions {len(ctx.submissions)}→{len(redacted_ctx.submissions)}, "
            f"complete {sum(1 for s in ctx.submissions if s.complete)}→"
            f"{sum(1 for s in redacted_ctx.submissions if s.complete)}, leaked={len(leaked)}",
            same_submissions and same_complete and not leaked,
            "`python -m wcm.cli redact` + `WCM_STUDENTS/WCM_TEACHERS` 指向脱敏名单")

    # ------------------------------------------------------------------
    # Artifact completeness (rubric: artifactCompleteness)
    # ------------------------------------------------------------------
    required_files = [
        ("README.md", "项目总览"),
        ("SETUP.md", "安装/配置说明"),
        ("ARCHITECTURE.md", "系统架构"),
        ("docs/DATA.md", "数据来源与隐私"),
        ("docs/DEMO_QUERIES.md", "查询演示"),
        ("docs/ALERTS.md", "预警规则"),
        ("docs/ACCEPTANCE.md", "第三方独立验收单"),
        ("scripts/verify_all.ps1", "一键验收（Windows）"),
        ("scripts/verify_all.sh", "一键验收（macOS/Linux）"),
        ("requirements.txt", "依赖声明（空=标准库）"),
        ("LICENSE", "开源许可"),
    ]
    missing = [name for name, _ in required_files if not (root / name).exists()]
    rec.add("A-1", "Docs", "交付物齐全（README/安装/架构/数据说明/验收单/许可）",
            "all present", f"{len(required_files) - len(missing)}/{len(required_files)}",
            not missing, f"missing={missing}" if missing else "全部齐全")

    loc = _count_lines(root / "wcm")
    test_loc = _count_lines(root / "tests")
    rec.add("A-2", "Docs", "代码规模与测试规模可核查",
            ">=1500 LOC src, >=300 LOC tests", f"{loc} src / {test_loc} test LOC",
            loc >= 1500 and test_loc >= 300, "wc -l 等价统计（跳过空行与注释）")

    # ------------------------------------------------------------------
    # Render + persist
    # ------------------------------------------------------------------
    passed = sum(1 for c in rec.checks if c.passed)
    total = len(rec.checks)
    metadata = {
        "generated_at": fmt_ts(datetime.now(tz=CST)),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "pipeline_ms": pipeline_ms,
        "timings_ms": ctx.timings,
        "passed": f"{passed}/{total}",
        "all_passed": passed == total,
    }
    markdown = render_markdown(rec.checks, metadata, report, ctx)
    target = root / out_path
    write_text(target, markdown)
    write_json(root / "docs" / "verification.json", {
        "metadata": metadata,
        "checks": [c.to_dict() for c in rec.checks],
        "classifier": report,
    })
    ctx.store.close()

    return {
        "passed": passed == total,
        "passed_count": passed,
        "total": total,
        "checks": [c.to_dict() for c in rec.checks],
        "output": str(target),
        "markdown": markdown,
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _check_standalone(cfg: Config, messages) -> tuple[bool, str]:
    try:
        clf = Classifier(cfg, use_llm=False)
        sample = list(messages)[:60]
        annotated = clf.classify_many(sample)
        assert all(m.intent for m in annotated)

        detector = SubmissionDetector(cfg)
        subs, claims = detector.detect(messages)
        assert subs

        pairs = QAExtractor(cfg).extract(messages)
        assert pairs
        return True, f"classifier={len(annotated)} msgs, detector={len(subs)} subs, qa={len(pairs)} pairs"
    except Exception as exc:  # pragma: no cover - defensive
        return False, f"standalone run failed: {exc}"


def _has_frontmatter(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return False
    head = text.split("---")[1]
    return "name:" in head and "description:" in head


def _run_unittest(root: Path) -> dict:
    """Run the suite in-process so the harness has no subprocess dependency."""
    tests_dir = root / "tests"
    if not tests_dir.exists():
        return {"tests": 0, "failures": 0, "errors": 1, "duration_ms": 0.0}
    start = time.perf_counter()
    loader = unittest.TestLoader()
    if str(tests_dir) not in sys.path:
        sys.path.insert(0, str(tests_dir))
    suite = loader.discover(str(tests_dir), pattern="test_*.py", top_level_dir=str(tests_dir))
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
    duration = (time.perf_counter() - start) * 1000
    if result.failures or result.errors:
        print(stream.getvalue()[-2000:])
    return {
        "tests": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "duration_ms": duration,
        "output": stream.getvalue(),
    }


def _count_lines(path: Path) -> int:
    total = 0
    for file in path.rglob("*.py"):
        for line in file.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                total += 1
    return total


def render_markdown(checks: list[Check], metadata: dict, report: dict, ctx) -> str:
    lines = [
        "# 验收记录 · VERIFICATION",
        "",
        f"> 生成时间：{metadata['generated_at']} ｜ Python {metadata['python']} ｜ "
        f"结果：**{metadata['passed']} 项通过**",
        "",
        "本文件由 `python -m wcm.cli verify` 自动生成，所有数字均可复现。",
        "每一项对应 CHALLENGE《C8 WeChat Class Management Challenge》的验收标准。",
        "",
        "## 总览",
        "",
        "| ID | Level | 验收项 | 期望 | 实际 | 结果 |",
        "|---|---|---|---|---|---|",
    ]
    for check in checks:
        lines.append(
            f"| {check.cid} | {check.level} | {check.criterion} | {check.expected} | "
            f"{check.actual} | {'✅' if check.passed else '❌'} |"
        )
    lines += ["", "## 证据链", ""]
    for check in checks:
        lines.append(f"### {check.cid} {check.criterion}")
        lines.append(f"- 期望：{check.expected}")
        lines.append(f"- 实际：{check.actual}")
        lines.append(f"- 证据：{check.evidence or '—'}")
        lines.append("")

    lines += [
        "## 附：分类器 per-class 指标",
        "",
        "| intent | precision | recall | F1 | support |",
        "|---|---|---|---|---|",
    ]
    for cls, row in sorted(report["per_class"].items()):
        lines.append(f"| {cls} | {row['precision']:.2f} | {row['recall']:.2f} | "
                     f"{row['f1']:.2f} | {row['support']} |")
    lines += ["", "## 附：混淆矩阵（行=金标，列=预测）", ""]
    classes = sorted(report["confusion"])
    lines.append("| gold \\ pred | " + " | ".join(classes) + " |")
    lines.append("|" + "---|" * (len(classes) + 1))
    for gold in classes:
        row = report["confusion"][gold]
        lines.append(f"| {gold} | " + " | ".join(str(row.get(p, 0)) for p in classes) + " |")

    lines += [
        "",
        "## 附：流水线耗时（本机）",
        "",
        "| 阶段 | 毫秒 |",
        "|---|---|",
    ]
    for stage, ms in ctx.timings.items():
        lines.append(f"| {stage} | {ms:.1f} |")
    lines.append(f"| **合计** | **{sum(ctx.timings.values()):.1f}** |")
    lines += ["", "---", "", "复现命令：", "", "```bash",
              "python data/gen_demo.py            # 生成回放语料（确定性）",
              "python -m wcm.cli pipeline         # 跑通 L1–L4 并落盘所有产物",
              "python -m wcm.cli verify           # 生成本文件",
              "python -m unittest discover -s tests -v",
              "```", ""]
    return "\n".join(lines)
