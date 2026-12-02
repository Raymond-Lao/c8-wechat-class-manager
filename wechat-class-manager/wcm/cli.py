"""Command-line interface — the surface the challenge brief specifies.

    python wechat_bridge.py --group "Elite20" --days 7 --output messages.jsonl

plus the sub-commands for every layer:

    python -m wcm.cli bridge    ...     Layer 1  data bridge
    python -m wcm.cli classify  ...     Layer 2  classifier + accuracy report
    python -m wcm.cli detect    ...     Layer 2  submission matrix
    python -m wcm.cli qa        ...     Layer 2  Q&A pairs
    python -m wcm.cli graph     ...     Layer 3  build/export the property graph
    python -m wcm.cli ask       "..."   Layer 3  natural-language query
    python -m wcm.cli watch     ...     Layer 4  incremental watcher
    python -m wcm.cli alerts    ...     Layer 4  alert report
    python -m wcm.cli report    ...     Layer 4  weekly report
    python -m wcm.cli dashboard ...     Layer 4  local web dashboard
    python -m wcm.cli verify    ...     acceptance checks -> docs/VERIFICATION.md
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .bridge import BridgeError, extract
from .classifier import Classifier, evaluate, load_labels, print_report
from .config import Config, ConfigError
from .detector import SubmissionDetector
from .graph import build_graph
from .qa import QAExtractor
from .util import CST, ensure_dir, fmt_ts, get_logger, parse_ts, project_root, write_json, write_text

log = get_logger("wcm.cli")


def _print_json(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _truthy(value: str) -> bool:
    return str(value).lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_bridge(args) -> int:
    cfg = Config()
    summary = extract(group=args.group, days=args.days, output=args.output,
                      source=args.source, cfg=cfg)
    if args.until:
        log.info("window anchored at %s", args.until)
    _print_json(summary)
    print(f"\n✅ 提取 {summary['count']} 条消息 -> {summary['output']}")
    return 0


def cmd_classify(args) -> int:
    from .pipeline import run

    cfg = Config()
    ctx = run(cfg=cfg, use_llm=args.use_llm, messages=None)
    labels = load_labels(cfg.root / args.labels)
    report = evaluate(ctx.messages, labels)
    print(print_report(report))
    if args.output:
        write_json(cfg.root / args.output, report)
        print(f"\nwritten: {args.output}")
    ctx.store.close()
    return 0 if report["accuracy"] >= args.threshold else 1


def cmd_detect(args) -> int:
    from .pipeline import run

    ctx = run(cfg=Config())
    detector = SubmissionDetector(ctx.cfg)
    payload = {
        "summary": detector.summary(ctx.submissions),
        "matrix": detector.matrix(ctx.submissions),
        "missing": detector.missing_report(ctx.submissions, args.challenge) if args.challenge
        else detector.missing_report(ctx.submissions),
        "claims": [c.to_dict() for c in ctx.claims],
    }
    if args.output:
        write_json(ctx.cfg.root / args.output, payload)
        print(f"written: {args.output}")
    if args.matrix_only:
        print_matrix(payload["matrix"])
    else:
        _print_json(payload["summary"])
        print_matrix(payload["matrix"])
        print(f"\n缺交/不齐：{len(payload['missing'])} 条；'说交了没附件'：{len(payload['claims'])} 条")
    ctx.store.close()
    return 0


def print_matrix(matrix: dict) -> None:
    challenges = matrix["challenges"]
    header = "学生".ljust(6) + "".join(c.rjust(5) for c in challenges) + "  完成"
    print("\n" + header)
    print("-" * len(header))
    for row in matrix["rows"]:
        line = row["student_name"].ljust(6) + "".join(str(row[c]).rjust(5) for c in challenges)
        print(line + f"  {row['complete_count']}/{len(challenges)}")


def cmd_qa(args) -> int:
    from .pipeline import run

    ctx = run(cfg=Config())
    extractor = QAExtractor(ctx.cfg)
    stats = extractor.stats(ctx.qa_pairs)
    _print_json(stats)
    for pair in sorted(ctx.qa_pairs, key=lambda p: -p.quality_score)[: args.top]:
        print(f"\nQ: {pair.question}\nA({pair.answerer_name}): {pair.answer}\n   质量 {pair.quality_score} ｜ 标签 {pair.topic_tags}")
    if args.output:
        write_json(ctx.cfg.root / args.output, [p.to_dict() for p in ctx.qa_pairs])
        print(f"\nwritten: {args.output}")
    ctx.store.close()
    return 0


def cmd_graph(args) -> int:
    from .pipeline import run

    ctx = run(cfg=Config())
    counts = ctx.store.counts()
    _print_json(counts)
    if args.export:
        path = ctx.store.export_json(args.export)
        print(f"\nexported: {path}")
    if args.sample:
        for node in ctx.store.nodes_of_type("Student")[:3]:
            out = ctx.store.edges_from(node.id)
            print(f"\n{node.key}: {len(out)} out-edges "
                  f"({', '.join(sorted({e['type'] for e in out}))})")
    ctx.store.close()
    return 0


def cmd_ask(args) -> int:
    from .pipeline import run

    ctx = run(cfg=Config())
    for question in args.questions:
        answer = ctx.ask(question)
        print(f"\n❓ {question}\n{'─' * 60}\n{answer.text}\n")
        if args.json:
            _print_json(answer.to_dict())
    ctx.store.close()
    return 0


def cmd_demo(args) -> int:
    from .query import QueryEngine
    from .pipeline import run

    ctx = run(cfg=Config())
    questions = QueryEngine.DEMO_QUESTIONS
    outputs = []
    for question in questions:
        answer = ctx.ask(question)
        outputs.append(answer.to_dict())
        print(f"\n❓ {question}\n{'─' * 68}\n{answer.text}\n")
    if args.output:
        write_json(ctx.cfg.root / args.output, outputs)
        print(f"written: {args.output}")
    ctx.store.close()
    return 0


def cmd_watch(args) -> int:
    from .watcher import Watcher, demoTicks
    from .bridge import load_messages

    cfg = Config()
    watcher = Watcher(cfg, report_every=args.report_every)
    if args.demo_slices:
        results = demoTicks(cfg, load_messages(cfg=cfg), steps=args.demo_slices)
    elif args.ticks:
        results = watcher.loop(interval_seconds=args.interval, max_ticks=args.ticks)
    else:
        results = [watcher.tick()]
    for result in results:
        print(json.dumps(result.to_dict(), ensure_ascii=False))
    total_new = sum(r.new_messages for r in results)
    print(f"\n✅ {len(results)} tick(s), {total_new} new message(s), "
          f"checkpoint={'data/state/checkpoint.json'}")
    return 0


def cmd_alerts(args) -> int:
    from .alerts import AlertEngine
    from .pipeline import run

    ctx = run(cfg=Config())
    markdown = AlertEngine.to_markdown(ctx.alerts, now=ctx.now)
    print(markdown)
    if args.output:
        write_text(ctx.cfg.root / args.output, markdown)
        print(f"written: {args.output}")
    ctx.store.close()
    return 0


def cmd_report(args) -> int:
    from .report import ReportEngine
    from .pipeline import run

    ctx = run(cfg=Config())
    report = ctx.report(days=args.days, label=args.label)
    print(report.markdown)
    if args.save:
        saved = ReportEngine(ctx.cfg).save(report, out_dir=args.out_dir)
        print(f"\nwritten: {saved.path}")
    ctx.store.close()
    return 0


def cmd_dashboard(args) -> int:
    from . import dashboard
    from .pipeline import run

    ctx = run(cfg=Config())
    if args.snapshot:
        path = dashboard.write_snapshot(ctx, args.snapshot)
        print(f"📄 snapshot: {path}")
        ctx.store.close()
        return 0
    print(f"📊 dashboard: http://{args.host}:{args.port}  (Ctrl+C to stop)")
    try:
        dashboard.run(ctx, port=args.port, host=args.host)
    finally:
        ctx.store.close()
    return 0


def cmd_annotate(args) -> int:
    from .annotate import import_csv, sample
    from .pipeline import run

    cfg = Config()
    if args.import_csv:
        result = import_csv(args.import_csv, args.labels_out)
        _print_json(result)
        return 0
    ctx = run(cfg=cfg)
    task = sample(ctx.messages, n=args.sample, seed=args.seed)
    _print_json({"sample": task.path, "count": task.count, "by_intent": task.by_intent})
    print("\n" + task.instructions)
    ctx.store.close()
    return 0


def cmd_calibrate(args) -> int:
    from .annotate import calibrate, import_csv
    from .classifier import load_labels
    from .pipeline import run

    cfg = Config()
    if args.import_csv:
        result = import_csv(args.import_csv, args.labels)
        _print_json(result)
    ctx = run(cfg=cfg)
    labels = load_labels(cfg.root / args.labels)
    report = calibrate(ctx.messages, labels, source=args.label_source)
    print(report.markdown)
    if args.output:
        write_text(cfg.root / args.output, report.markdown)
        print(f"\nwritten: {args.output}")
    ctx.store.close()
    return 0 if report.accuracy >= args.threshold else 1


def cmd_stress(args) -> int:
    from .classifier import evaluate, load_labels
    from .pipeline import run
    from .stress import run_stress, save_stress

    cfg = Config()
    ctx = run(cfg=cfg)
    labels = load_labels(cfg.root / "data" / "labels.jsonl")
    baseline = evaluate(ctx.messages, labels)
    complete = sum(1 for s in ctx.submissions if s.complete)
    report = run_stress(cfg, ctx.messages, labels, baseline["accuracy"], complete,
                        len(ctx.qa_pairs), quick=args.quick)
    print(report["markdown"])
    if not args.no_save:
        path = save_stress(report, args.output)
        print(f"\nwritten: {path}")
    ctx.store.close()
    return 0


def cmd_redact(args) -> int:
    from .redact import redact, redact_file

    cfg = Config()
    if args.source:
        result = redact_file(cfg, args.source, args.out_dir)
    else:
        from .pipeline import run

        ctx = run(cfg=cfg)
        result = redact(cfg, ctx.messages, args.out_dir)
        ctx.store.close()
    _print_json(result)
    print("\n✅ 脱敏语料已生成；map.json 已在 .gitignore 中，不要提交。")
    return 0


def cmd_pipeline(args) -> int:
    from .pipeline import run

    cfg = Config()
    stream = None
    if getattr(args, "messages", None):
        from .bridge import load_messages

        stream = load_messages(cfg.root / args.messages, cfg=cfg)
    ctx = run(cfg=cfg, use_llm=args.use_llm, messages=stream)
    summary = ctx.summary()
    paths = ctx.save(out_dir=args.out_dir)
    report = ctx.report()
    from .report import ReportEngine

    saved = ReportEngine(ctx.cfg).save(report, out_dir=args.out_dir)
    paths["report_md"] = saved.path
    _print_json(summary)
    print("\nartifacts:")
    for key, path in paths.items():
        print(f"  {key:12s} {path}")
    ctx.store.close()
    return 0


def cmd_verify(args) -> int:
    from .verify import run_verification

    report = run_verification(Config(), out_path=args.output, verbose=True)
    print(f"\n{'✅ PASS' if report['passed'] else '❌ FAIL'}  {report['passed_count']}/{report['total']} checks")
    return 0 if report["passed"] else 1


def cmd_lint(args) -> int:
    cfg = Config()
    problems = cfg.validate()
    if problems:
        print("❌ config problems:")
        for problem in problems:
            print("  -", problem)
        return 1
    print("✅ config ok")
    print(f"  students: {len(cfg.students)}")
    print(f"  challenges: {', '.join(cfg.challenge_ids)}")
    print(f"  routing: {json.dumps(cfg.routing, ensure_ascii=False)}")
    return 0


def cmd_skills(args) -> int:
    from .registry import SkillRegistry

    registry = SkillRegistry()
    if args.build:
        path = registry.write_manifest(args.build if args.build != "auto" else None)
        print(f"manifest written: {path}")
    problems = registry.validate()
    if problems:
        print("❌ skill manifest problems:")
        for problem in problems:
            print("  -", problem)
        return 1
    skills = registry.load()
    if args.json:
        _print_json(registry.manifest())
        return 0
    print(f"✅ {len(skills)} skills, manifests valid (name/module/python/triggers/boundaries)")
    for skill in skills:
        print(f"  - {skill.name:22s} v{skill.version}  cli={' '.join(skill.cli_path):18s} {skill.description[:44]}…")
    if args.route:
        matches = registry.route(args.route)
        print(f"\nroute({args.route!r}) -> {matches or 'no trigger matched'}")
    return 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wcm", description="wechat-class-manager CLI",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__)
    parser.add_argument("--version", action="version", version=f"wcm {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("bridge", help="Layer 1: extract + normalize a group message stream")
    p.add_argument("--group", required=True, help="group name or chatroom id")
    p.add_argument("--days", type=int, default=7, help="look-back window in days (default 7)")
    p.add_argument("--output", default="data/messages.jsonl", help="output JSONL path")
    p.add_argument("--source", choices=["jsonl", "chatlog", "wechat-cli"], help="override adapter")
    p.add_argument("--until", help="anchor the window at this ISO timestamp")
    p.set_defaults(func=cmd_bridge)

    p = sub.add_parser("classify", help="Layer 2: classify messages and score accuracy")
    p.add_argument("--labels", default="data/labels.jsonl")
    p.add_argument("--threshold", type=float, default=0.70, help="fail below this accuracy")
    p.add_argument("--use-llm", type=_truthy, default=False, help="enable LLM fallback (needs key)")
    p.add_argument("--output", help="write the evaluation JSON here")
    p.set_defaults(func=cmd_classify)

    p = sub.add_parser("detect", help="Layer 2: submission detection + completeness matrix")
    p.add_argument("--challenge", help="restrict the missing report to one challenge")
    p.add_argument("--matrix-only", action="store_true")
    p.add_argument("--output", help="write JSON here")
    p.set_defaults(func=cmd_detect)

    p = sub.add_parser("qa", help="Layer 2: extract Q&A pairs")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--output")
    p.set_defaults(func=cmd_qa)

    p = sub.add_parser("graph", help="Layer 3: build/export the property graph")
    p.add_argument("--export", default="data/out/graph_export.json")
    p.add_argument("--sample", action="store_true", help="print a sample traversal")
    p.set_defaults(func=cmd_graph)

    p = sub.add_parser("ask", help="Layer 3: ask a natural-language question")
    p.add_argument("questions", nargs="+")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("demo", help="Layer 3: run the 8 demo questions")
    p.add_argument("--output", default="data/out/demo_queries.json")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("watch", help="Layer 4: incremental watcher")
    p.add_argument("--ticks", type=int, help="run N ticks then stop")
    p.add_argument("--interval", type=int, default=60, help="seconds between ticks")
    p.add_argument("--report-every", type=int, default=1)
    p.add_argument("--demo-slices", type=int, help="replay the stream in N slices")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("alerts", help="Layer 4: alert report")
    p.add_argument("--output")
    p.set_defaults(func=cmd_alerts)

    p = sub.add_parser("report", help="Layer 4: weekly report")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--label")
    p.add_argument("--save", action="store_true")
    p.add_argument("--out-dir", default="data/out")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("dashboard", help="Layer 4: local web dashboard")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--snapshot", help="write a standalone HTML snapshot and exit")
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("pipeline", help="run everything and write all artifacts")
    p.add_argument("--out-dir", default="data/out")
    p.add_argument("--messages", help="use this JSONL stream instead of config/source")
    p.add_argument("--use-llm", type=_truthy, default=False)
    p.set_defaults(func=cmd_pipeline)

    p = sub.add_parser("verify", help="run acceptance checks against CHALLENGE acceptance criteria")
    p.add_argument("--output", default="docs/VERIFICATION.md")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("annotate", help="sample messages for human labelling / import labels")
    p.add_argument("--sample", type=int, default=150, help="how many messages to sample")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--import-csv", dest="import_csv", help="import a filled sample.csv")
    p.add_argument("--labels-out", dest="labels_out", default="data/labels_real.jsonl")
    p.set_defaults(func=cmd_annotate)

    p = sub.add_parser("calibrate", help="score the classifier on human labels + error analysis")
    p.add_argument("--labels", default="data/labels_real.jsonl")
    p.add_argument("--import-csv", dest="import_csv", help="import a filled sample.csv first")
    p.add_argument("--threshold", type=float, default=0.70, help="exit 1 below this accuracy")
    p.add_argument("--label-source", dest="label_source", default="人工标注（sample.csv 导入）",
                   help="describe where the labels came from (honesty in the report header)")
    p.add_argument("--output", default="docs/CALIBRATION.md")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("stress", help="degradation + scale experiments -> docs/STRESS.md")
    p.add_argument("--quick", action="store_true", help="skip the 7x scale experiment")
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--output", default="docs/STRESS.md")
    p.set_defaults(func=cmd_stress)

    p = sub.add_parser("redact", help="pseudonymise an export so it can be committed")
    p.add_argument("--source", help="JSONL export to redact (default: current stream)")
    p.add_argument("--out-dir", default="data/redacted")
    p.set_defaults(func=cmd_redact)

    p = sub.add_parser("lint", help="validate config + roster")
    p.set_defaults(func=cmd_lint)

    p = sub.add_parser("skills", help="list/validate packaged agent skills (skill.json manifests)")
    p.add_argument("--json", action="store_true", help="print the aggregate manifest")
    p.add_argument("--validate", action="store_true", help="validate manifests (default behaviour)")
    p.add_argument("--build", nargs="?", const="auto", help="write skills/manifest.json")
    p.add_argument("--route", help="which skills match this utterance")
    p.set_defaults(func=cmd_skills)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (BridgeError, ConfigError) as exc:
        print(f"\n❌ {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
