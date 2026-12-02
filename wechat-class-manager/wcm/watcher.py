"""Layer 4a — watcher: incremental, idempotent, checkpointed.

The watcher is what turns the project from "a script you run" into "a system that
runs".  Every tick:

1. read the source (JSONL / chatlog / wechat-cli)
2. keep only messages **after** the checkpoint, plus any never-seen msg_id
3. re-run Layer 2 on a *small context slice* + the new messages
4. upsert into the graph (so replaying a tick cannot duplicate nodes)
5. append new alerts, regenerate the report on schedule
6. persist the checkpoint atomically

Failure behaviour matters more than the happy path: if the source is unavailable the
tick is skipped and the checkpoint is **not** advanced, so nothing is ever silently
dropped.  ``--once`` is what CI runs; ``--loop`` is what a teacher's laptop runs.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Sequence

from .alerts import AlertEngine
from .bridge import annotate_senders, load_messages
from .classifier import Classifier
from .config import Config
from .detector import SubmissionDetector
from .graph import GraphStore, build_graph
from .linker import ChallengeLinker
from .qa import QAExtractor
from .schema import Alert, Message
from .util import CST, ensure_dir, fmt_ts, get_logger, parse_ts, project_root, read_json, write_json, write_text

log = get_logger("wcm.watcher")

CHECKPOINT_VERSION = 1


@dataclass
class TickResult:
    tick: int
    started_at: str
    new_messages: int
    total_messages: int
    new_submissions: int
    new_alerts: int
    report_written: str | None = None
    skipped: str | None = None
    duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class Watcher:
    def __init__(
        self,
        cfg: Config | None = None,
        state_dir: str | Path = "data/state",
        out_dir: str | Path = "data/out",
        report_every: int = 1,
        source: str | None = None,
        graph_path: str | Path = "data/graph.db",
    ) -> None:
        self.cfg = cfg or Config()
        self.state_dir = Path(state_dir) if Path(state_dir).is_absolute() else project_root() / state_dir
        self.out_dir = Path(out_dir) if Path(out_dir).is_absolute() else project_root() / out_dir
        ensure_dir(self.state_dir)
        ensure_dir(self.out_dir)
        self.checkpoint_path = self.state_dir / "checkpoint.json"
        self.history_path = self.state_dir / "watch_history.jsonl"
        self.report_every = max(1, int(report_every))
        self.source = source
        self.graph_path = graph_path
        self.detector = SubmissionDetector(self.cfg)
        self.extractor = QAExtractor(self.cfg)
        self.linker = ChallengeLinker(self.cfg)
        self.clf = Classifier(self.cfg)

    # -- checkpoint ------------------------------------------------------
    def load_checkpoint(self) -> dict:
        data = read_json(self.checkpoint_path, default=None)
        if not data:
            return {"version": CHECKPOINT_VERSION, "last_timestamp": None,
                    "seen_ids": [], "tick": 0, "processed_total": 0}
        return data

    def save_checkpoint(self, checkpoint: dict) -> None:
        checkpoint["version"] = CHECKPOINT_VERSION
        # keep the id set bounded: 5k ids is ~120 KB and far beyond any tick window
        checkpoint["seen_ids"] = checkpoint.get("seen_ids", [])[-5000:]
        write_json(self.checkpoint_path, checkpoint)

    # -- one tick --------------------------------------------------------
    def tick(self, messages: Sequence[Message] | None = None, write_report: bool | None = None) -> TickResult:
        started = time.perf_counter()
        checkpoint = self.load_checkpoint()
        tick_no = int(checkpoint.get("tick", 0)) + 1
        seen = set(checkpoint.get("seen_ids", []))
        last_ts = parse_ts(checkpoint["last_timestamp"]) if checkpoint.get("last_timestamp") else None

        try:
            stream = list(messages) if messages is not None else load_messages(cfg=self.cfg)
        except Exception as exc:  # source unavailable -> do not advance checkpoint
            log.error("source unavailable: %s", exc)
            return TickResult(tick_no, fmt_ts(datetime.now(tz=CST)), 0, 0, 0, 0,
                              skipped=str(exc), duration_ms=round((time.perf_counter() - started) * 1000, 2))

        stream.sort(key=lambda m: m.timestamp)
        new = [m for m in stream if m.msg_id not in seen and (last_ts is None or m.timestamp > last_ts)]
        if not new:
            checkpoint["tick"] = tick_no
            checkpoint["last_tick_at"] = fmt_ts(datetime.now(tz=CST))
            self.save_checkpoint(checkpoint)
            return TickResult(tick_no, fmt_ts(datetime.now(tz=CST)), 0, len(stream), 0, 0,
                              skipped="no new messages",
                              duration_ms=round((time.perf_counter() - started) * 1000, 2))

        # Context slice: reuse the last 50 messages so an answer can still be paired with
        # a question that arrived before this tick.
        context = [m for m in stream if last_ts is None or m.timestamp >= last_ts - timedelta(hours=24)][-50:]
        batch = sorted({m.msg_id: m for m in (context + new)}.values(), key=lambda m: m.timestamp)
        annotate_senders(batch, self.cfg)
        self.clf.classify_many(batch)
        self.linker.link_many(batch)

        submissions, claims = self.detector.detect(batch)
        qa_pairs = self.extractor.extract(batch)
        store = build_graph(self.cfg, batch, submissions, qa_pairs,
                            path=self.graph_path, reset=False)
        now = new[-1].timestamp
        alerts = AlertEngine(self.cfg, now=now).run(batch, submissions, claims)
        new_alerts = [a for a in alerts if a.created_at >= new[-1].timestamp - timedelta(minutes=1)]
        store.close()

        # append alerts to the run log (dedupe by alert_id)
        alert_log_path = self.out_dir / "alerts.jsonl"
        existing = set()
        if alert_log_path.exists():
            for line in alert_log_path.read_text(encoding="utf-8").splitlines():
                try:
                    existing.add(json.loads(line)["alert_id"])
                except (json.JSONDecodeError, KeyError):
                    continue
        with alert_log_path.open("a", encoding="utf-8") as fh:
            for alert in alerts:
                if alert.alert_id in existing:
                    continue
                fh.write(json.dumps(alert.to_dict(), ensure_ascii=False) + "\n")

        checkpoint.update({
            "tick": tick_no,
            "last_timestamp": fmt_ts(new[-1].timestamp),
            "last_tick_at": fmt_ts(datetime.now(tz=CST)),
            "seen_ids": list(seen | {m.msg_id for m in new}),
            "processed_total": int(checkpoint.get("processed_total", 0)) + len(new),
        })
        self.save_checkpoint(checkpoint)

        report_path = None
        if write_report if write_report is not None else (tick_no % self.report_every == 0):
            from .pipeline import run as run_pipeline
            ctx = run_pipeline(cfg=self.cfg, messages=stream, reset_graph=True,
                               graph_path=self.graph_path)
            report = ctx.report(days=7, label=f"Elite20 自动周报 · tick {tick_no}")
            from .report import ReportEngine
            saved = ReportEngine(self.cfg).save(report, out_dir=str(self.out_dir))
            report_path = saved.path
            ctx.store.close()

        result = TickResult(
            tick=tick_no,
            started_at=fmt_ts(datetime.now(tz=CST)),
            new_messages=len(new),
            total_messages=len(stream),
            new_submissions=len(submissions),
            new_alerts=len(new_alerts),
            report_written=report_path,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        with self.history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n")
        write_text(self.out_dir / "last_tick.md", _tick_markdown(result))
        log.info("tick %d: +%d messages, %d submissions, %d alerts (%.0f ms)",
                 tick_no, len(new), len(submissions), len(new_alerts), result.duration_ms)
        return result

    # -- loop ------------------------------------------------------------
    def loop(self, interval_seconds: int = 60, max_ticks: int | None = None) -> list[TickResult]:
        results: list[TickResult] = []
        tick = 0
        while max_ticks is None or tick < max_ticks:
            tick += 1
            results.append(self.tick())
            if max_ticks is not None and tick >= max_ticks:
                break
            log.info("sleeping %ds until next tick", interval_seconds)
            time.sleep(interval_seconds)
        return results


def _tick_markdown(result: TickResult) -> str:
    lines = [
        f"# Watcher tick {result.tick}",
        "",
        f"- 时间：{result.started_at}",
        f"- 新增消息：{result.new_messages} / 总量 {result.total_messages}",
        f"- 本次识别提交：{result.new_submissions}",
        f"- 新增预警：{result.new_alerts}",
        f"- 耗时：{result.duration_ms:.0f} ms",
    ]
    if result.skipped:
        lines.append(f"- 跳过原因：{result.skipped}")
    if result.report_written:
        lines.append(f"- 周报：{result.report_written}")
    return "\n".join(lines) + "\n"


def demoTicks(cfg: Config, stream: Sequence[Message], steps: int = 4) -> list[TickResult]:
    """Replay a stream in slices — used by the video/demo and by tests."""
    watcher = Watcher(cfg)
    ordered = sorted(stream, key=lambda m: m.timestamp)
    results = []
    size = max(1, len(ordered) // steps)
    for idx in range(steps):
        slice_ = ordered[: size * (idx + 1)] if idx < steps - 1 else ordered
        results.append(watcher.tick(slice_, write_report=(idx == steps - 1)))
    return results
