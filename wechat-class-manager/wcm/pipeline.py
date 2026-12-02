"""Pipeline orchestration — the one function every front-end calls.

    messages -> classify -> link -> detect -> extract Q&A -> graph -> alerts -> report

Keeping the wiring in one place is what makes the system *reusable*: the CLI, the
watcher, the dashboard and the tests all call :func:`run` and get the same objects, so
there is exactly one definition of "what the class looks like right now".
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .alerts import AlertEngine
from .bridge import annotate_senders, load_messages
from .classifier import Classifier
from .config import Config
from .detector import Claim, SubmissionDetector
from .graph import GraphStore, build_graph
from .linker import ChallengeLinker, Link
from .qa import QAExtractor
from .query import Answer, QueryEngine
from .report import ReportEngine
from .schema import Alert, Message, QAPair, Submission
from .util import CST, ensure_dir, fmt_ts, get_logger, project_root, write_json

log = get_logger("wcm.pipeline")


@dataclass
class Context:
    cfg: Config
    messages: list[Message]
    submissions: list[Submission]
    claims: list[Claim]
    qa_pairs: list[QAPair]
    links: list[Link]
    store: GraphStore
    alerts: list[Alert]
    now: datetime
    timings: dict = field(default_factory=dict)

    # -- convenience -----------------------------------------------------
    def ask(self, question: str) -> Answer:
        return QueryEngine(self.cfg, self.store, self.messages, self.submissions,
                           self.qa_pairs, self.now).ask(question)

    def matrix(self) -> dict:
        return SubmissionDetector(self.cfg).matrix(self.submissions)

    def summary(self) -> dict:
        detector = SubmissionDetector(self.cfg)
        by_intent: dict[str, int] = {}
        for msg in self.messages:
            by_intent[msg.intent or "unknown"] = by_intent.get(msg.intent or "unknown", 0) + 1
        return {
            "group": self.cfg.group.get("group", {}).get("name"),
            "now": fmt_ts(self.now),
            "window": {"first": fmt_ts(self.messages[0].timestamp) if self.messages else None,
                       "last": fmt_ts(self.messages[-1].timestamp) if self.messages else None},
            "messages": len(self.messages),
            "by_intent": by_intent,
            "submissions": detector.summary(self.submissions),
            "qa": QAExtractor(self.cfg).stats(self.qa_pairs),
            "alerts": _alert_counts(self.alerts),
            "graph": self.store.counts(),
            "timings_ms": self.timings,
        }

    def report(self, days: int = 7, label: str | None = None):
        return ReportEngine(self.cfg).build(
            self.messages, self.submissions, self.qa_pairs, self.alerts,
            now=self.now, days=days, label=label,
        )

    # -- persistence -----------------------------------------------------
    def save(self, out_dir: str = "data/out", graph_export: bool = True) -> dict:
        base = Path(out_dir)
        if not base.is_absolute():
            base = project_root() / base
        ensure_dir(base)
        paths = {}
        paths["messages"] = str(base / "messages_normalized.jsonl")
        from .util import write_jsonl

        write_jsonl(paths["messages"], [m.to_dict() for m in self.messages])
        paths["submissions"] = str(write_json(base / "submissions.json", {
            "summary": SubmissionDetector(self.cfg).summary(self.submissions),
            "matrix": self.matrix(),
            "missing": SubmissionDetector(self.cfg).missing_report(self.submissions),
            "items": [s.to_dict() for s in self.submissions],
        }))
        paths["qa"] = str(write_json(base / "qa_pairs.json",
                                     [p.to_dict() for p in self.qa_pairs]))
        paths["alerts"] = str(write_json(base / "alerts.json",
                                         [a.to_dict() for a in self.alerts]))
        paths["claims"] = str(write_json(base / "claims.json",
                                         [c.to_dict() for c in self.claims]))
        paths["summary"] = str(write_json(base / "summary.json", self.summary()))
        paths["report"] = str(write_json(base / "report_snapshot.json", self.report().snapshot))
        if graph_export:
            paths["graph"] = str(self.store.export_json(base / "graph_export.json"))
        log.info("artifacts written under %s", base)
        return paths


def run(
    cfg: Config | None = None,
    source: str | None = None,
    graph_path: str | Path = "data/graph.db",
    use_llm: bool | None = None,
    now: datetime | None = None,
    messages: Sequence[Message] | None = None,
    reset_graph: bool = True,
) -> Context:
    """Run the full pipeline and return the shared :class:`Context`."""
    cfg = cfg or Config()
    timings: dict[str, float] = {}

    def timed(name: str, fn):
        start = time.perf_counter()
        result = fn()
        timings[name] = round((time.perf_counter() - start) * 1000, 2)
        return result

    if messages is None:
        messages = timed("load", lambda: load_messages(cfg=cfg))
    messages = list(messages)
    annotate_senders(messages, cfg)

    clf = Classifier(cfg, use_llm=use_llm)
    messages = timed("classify", lambda: clf.classify_many(messages))

    linker = ChallengeLinker(cfg)
    links = timed("link", lambda: linker.link_many(messages))

    detector = SubmissionDetector(cfg)
    submissions, claims = timed("detect", lambda: detector.detect(messages))

    extractor = QAExtractor(cfg)
    qa_pairs = timed("qa", lambda: extractor.extract(messages))

    store = timed("graph", lambda: build_graph(cfg, messages, submissions, qa_pairs,
                                               path=graph_path, reset=reset_graph))

    resolved_now = now or (messages[-1].timestamp if messages else datetime.now(tz=CST))
    engine = AlertEngine(cfg, now=resolved_now)
    alerts = timed("alerts", lambda: engine.run(messages, submissions, claims))

    ctx = Context(cfg=cfg, messages=messages, submissions=submissions, claims=claims,
                  qa_pairs=qa_pairs, links=links, store=store, alerts=alerts,
                  now=resolved_now, timings=timings)
    store.set_meta("last_pipeline_run", fmt_ts(datetime.now(tz=CST)))
    store.commit()
    log.info("pipeline done in %sms: %d msgs, %d submissions, %d qa, %d alerts",
             sum(timings.values()), len(messages), len(submissions), len(qa_pairs), len(alerts))
    return ctx


def _alert_counts(alerts: Sequence[Alert]) -> dict:
    counts: dict[str, int] = {}
    for alert in alerts:
        counts[alert.type] = counts.get(alert.type, 0) + 1
    counts["_total"] = len(alerts)
    return counts
