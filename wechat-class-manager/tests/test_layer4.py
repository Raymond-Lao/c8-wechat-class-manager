"""Layer 4 tests — alert rules, report, dashboard endpoints, incremental watcher."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

from helpers import ROOT, workspace_tmp, get_context
from wcm.alerts import AlertEngine
from wcm.config import Config
from wcm.dashboard import build_payload, make_handler, serve
from wcm.detector import Claim, SubmissionDetector
from wcm.report import ReportEngine
from wcm.schema import Message, Submission
from wcm.util import CST, parse_ts, write_jsonl

CFG = Config(ROOT)
NOW = parse_ts("2026-12-02T12:00:00+08:00")


def msg(msg_id, sender="wx_u002", nickname="张雨桐", ts="2026-11-20T20:00:00+08:00",
        content="x", intent="social", msg_type="text"):
    m = Message.from_dict({"msg_id": msg_id, "timestamp": ts,
                           "sender": {"wechat_id": sender, "nickname": nickname},
                           "type": msg_type, "content": content})
    m.intent = intent
    return m


def sub(student_id, student_name, cid, complete=True, ts="2026-11-20T20:00:00+08:00"):
    return Submission(
        submission_id=f"s_{student_id}_{cid}", student_id=student_id, student_name=student_name,
        challenge_id=cid, timestamp=parse_ts(ts),
        files=[], required_kinds=["产出"], present_kinds=["产出"] if complete else [],
        missing_kinds=[] if complete else ["产出"],
    )


class DeadlineRuleTest(unittest.TestCase):
    def test_upcoming_deadline_triggers(self):
        # C7 is due 2026-12-04, "now" is 2026-12-02 -> inside the 3-day window
        alerts = AlertEngine(CFG, now=NOW).run([msg("m1")], [])
        soon = [a for a in alerts if a.type == "deadline_soon"]
        self.assertTrue(soon)
        self.assertTrue(all(a.evidence["challenge"] == "C7" for a in soon))
        self.assertTrue(all(a.evidence["days_left"] <= 3 for a in soon))

    def test_far_deadline_does_not_trigger(self):
        alerts = AlertEngine(CFG, now=parse_ts("2026-11-01T12:00:00+08:00")).run([msg("m1")], [])
        soon = [a for a in alerts if a.type == "deadline_soon"]
        self.assertFalse([a for a in soon if a.evidence["challenge"] == "C8"])

    def test_overdue_triggers_for_unsubmitted(self):
        alerts = AlertEngine(CFG, now=NOW).run([msg("m1")], [])
        overdue = [a for a in alerts if a.type == "overdue"]
        self.assertTrue(overdue)
        self.assertTrue(all(a.severity == "high" for a in overdue))

    def test_complete_submission_clears_deadline(self):
        subs = [sub(s["student_id"], s["nickname"], "C7") for s in CFG.students]
        alerts = AlertEngine(CFG, now=NOW).run([msg("m1")], subs)
        self.assertFalse([a for a in alerts if a.type in ("deadline_soon", "overdue")
                          and a.evidence.get("challenge") == "C7"])


class SilentRuleTest(unittest.TestCase):
    def test_silent_student_detected(self):
        alerts = AlertEngine(CFG, now=NOW).run([msg("m1")], [])
        silent = [a for a in alerts if a.type == "silent_student"]
        self.assertEqual(len(silent), 20)  # only one message in the whole stream

    def test_recent_message_clears_silence(self):
        msgs = [msg(f"m{i}", sender=s["wechat_id"], nickname=s["nickname"],
                    ts="2026-12-01T20:00:00+08:00") for i, s in enumerate(CFG.students)]
        alerts = AlertEngine(CFG, now=NOW).run(msgs, [])
        self.assertFalse([a for a in alerts if a.type == "silent_student"])


class CompletionRuleTest(unittest.TestCase):
    def test_low_completion_triggers_for_finished_challenges(self):
        alerts = AlertEngine(CFG, now=NOW).run([msg("m1")], [])
        low = [a for a in alerts if a.type == "low_completion"]
        self.assertTrue(low)
        # C8 has not started (due 2026-12-31) so it must not be flagged
        self.assertNotIn("C8", {a.evidence["challenge"] for a in low})

    def test_high_completion_does_not_trigger(self):
        subs = [sub(s["student_id"], s["nickname"], "C1") for s in CFG.students]
        alerts = AlertEngine(CFG, now=parse_ts("2026-10-26T12:00:00+08:00")).run([msg("m1")], subs)
        self.assertNotIn("C1", {a.evidence.get("challenge") for a in alerts
                                if a.type == "low_completion"})


class ClaimRuleTest(unittest.TestCase):
    def test_claim_without_file_triggers(self):
        claim = Claim("S02", "张雨桐", "C5", "m9", parse_ts("2026-11-25T21:00:00+08:00"),
                      "我把 C5 发到助教邮箱了")
        alerts = AlertEngine(CFG, now=NOW).run([msg("m1")], [], [claim])
        self.assertTrue([a for a in alerts if a.type == "claimed_no_file"])

    def test_claim_with_matching_submission_is_silent(self):
        claim = Claim("S02", "张雨桐", "C5", "m9", parse_ts("2026-11-25T21:00:00+08:00"), "已提交")
        alerts = AlertEngine(CFG, now=NOW).run(
            [msg("m1")], [sub("S02", "张雨桐", "C5", ts="2026-11-26T10:00:00+08:00")], [claim])
        self.assertFalse([a for a in alerts if a.type == "claimed_no_file"])


class ActivityDropRuleTest(unittest.TestCase):
    def test_drop_detected(self):
        base = [msg(f"b{i}", ts="2026-11-10T20:00:00+08:00") for i in range(12)]
        alerts = AlertEngine(CFG, now=NOW).run(base, [])
        self.assertTrue([a for a in alerts if a.type == "activity_drop"])

    def test_stable_activity_not_flagged(self):
        msgs = ([msg(f"b{i}", ts="2026-11-10T20:00:00+08:00") for i in range(12)]
                + [msg(f"n{i}", ts="2026-12-01T20:00:00+08:00") for i in range(6)])
        alerts = AlertEngine(CFG, now=NOW).run(msgs, [])
        self.assertFalse([a for a in alerts if a.type == "activity_drop"])


class RealAlertsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def test_three_alert_types_on_real_data(self):
        types = {a.type for a in self.ctx.alerts}
        self.assertGreaterEqual(len(types), 3)

    def test_alerts_sorted_by_severity(self):
        order = {"high": 0, "medium": 1, "low": 2}
        severities = [order[a.severity] for a in self.ctx.alerts]
        self.assertEqual(severities, sorted(severities))

    def test_alert_ids_unique(self):
        ids = [a.alert_id for a in self.ctx.alerts]
        self.assertEqual(len(ids), len(set(ids)))

    def test_markdown_render(self):
        markdown = AlertEngine.to_markdown(self.ctx.alerts, now=self.ctx.now)
        self.assertIn("# 班级预警", markdown)
        self.assertIn("| 等级 |", markdown)


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.report = ReportEngine(CFG).build(
            cls.ctx.messages, cls.ctx.submissions, cls.ctx.qa_pairs, cls.ctx.alerts,
            now=cls.ctx.now, days=7)

    def test_sections_present(self):
        for heading in ("本周概览", "各挑战完成率", "活跃 Top 5", "本周最佳 Q&A", "风险与提醒", "下周建议"):
            self.assertIn(heading, self.report.markdown)

    def test_kpi_snapshot(self):
        kpi = self.report.snapshot["kpi"]
        self.assertGreater(kpi["messages"], 0)
        self.assertLessEqual(kpi["active_students"], kpi["total_students"])
        self.assertEqual(self.report.snapshot["window"]["days"], 7)

    def test_teachers_excluded_from_top_active(self):
        names = {row["name"] for row in self.report.snapshot["top_active"]}
        self.assertNotIn("王老师", names)
        self.assertNotIn("助教-小林", names)

    def test_completion_rows_cover_all_challenges(self):
        rows = self.report.snapshot["completion"]
        self.assertEqual(len(rows), 8)
        for row in rows:
            self.assertGreaterEqual(row["coverage"], 0.0)
            self.assertLessEqual(row["coverage"], 1.0)

    def test_markdown_has_tables(self):
        self.assertGreaterEqual(self.report.markdown.count("|---"), 3)

    def test_monthly_label(self):
        report = ReportEngine(CFG).build(
            self.ctx.messages, self.ctx.submissions, self.ctx.qa_pairs, self.ctx.alerts,
            now=self.ctx.now, days=30, label="Elite20 月报")
        self.assertIn("Elite20 月报", report.markdown)
        self.assertEqual(report.snapshot["window"]["days"], 30)


class DashboardPayloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.payload = build_payload(cls.ctx)

    def test_six_dimensions_present(self):
        for key in ("summary", "challenges", "activity", "alerts", "matrix", "qa"):
            self.assertIn(key, self.payload)
            self.assertTrue(self.payload[key])

    def test_summary_shape(self):
        summary = self.payload["summary"]
        self.assertIn("kpi", summary)
        self.assertIn("by_intent", summary)
        self.assertIn("graph", summary)

    def test_activity_series_is_14_days(self):
        self.assertEqual(len(self.payload["activity"]["series"]), 14)

    def test_matrix_rows(self):
        matrix = self.payload["matrix"]
        self.assertEqual(len(matrix["rows"]), 20)
        self.assertEqual(len(matrix["challenges"]), 8)

    def test_json_serialisable(self):
        json.dumps(self.payload, ensure_ascii=False)  # must not raise


class DashboardHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.payload = build_payload(cls.ctx)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(lambda: cls.payload))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type"), resp.read()

    def test_index_page(self):
        status, ctype, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        text = body.decode("utf-8")
        self.assertIn("班级管理仪表盘", text)
        self.assertIn("/api/summary", text)

    def test_api_summary(self):
        status, ctype, body = self._get("/api/summary")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ctype)
        self.assertIn("kpi", json.loads(body))

    def test_all_api_endpoints(self):
        for key in ("summary", "challenges", "activity", "alerts", "matrix", "qa", "health"):
            status, _, body = self._get(f"/api/{key}")
            self.assertEqual(status, 200, key)
            self.assertTrue(json.loads(body), key)

    def test_404_for_unknown(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/nope")
        self.assertEqual(ctx.exception.code, 404)


class WatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(workspace_tmp("wcm-watch"))
        self.ctx = get_context()
        self.messages = self.ctx.messages

    def test_incremental_ticks_and_idempotency(self):
        from wcm.watcher import Watcher

        watcher = Watcher(CFG, state_dir=self.tmp / "state", out_dir=self.tmp / "out",
                          graph_path=self.tmp / "graph.db")
        first = watcher.tick(self.messages[:300], write_report=False)
        second = watcher.tick(self.messages, write_report=False)
        third = watcher.tick(self.messages, write_report=False)
        self.assertEqual(first.new_messages, 300)
        self.assertGreater(second.new_messages, 0)
        self.assertEqual(third.new_messages, 0)
        self.assertEqual(third.skipped, "no new messages")

    def test_checkpoint_persisted(self):
        from wcm.watcher import Watcher

        watcher = Watcher(CFG, state_dir=self.tmp / "state2", out_dir=self.tmp / "out2",
                          graph_path=self.tmp / "graph2.db")
        watcher.tick(self.messages[:50], write_report=False)
        checkpoint = json.loads((self.tmp / "state2" / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(checkpoint["processed_total"], 50)
        self.assertTrue(checkpoint["last_timestamp"])
        self.assertEqual(len(checkpoint["seen_ids"]), 50)

    def test_source_failure_does_not_advance_checkpoint(self):
        from wcm.watcher import Watcher

        watcher = Watcher(CFG, state_dir=self.tmp / "state3", out_dir=self.tmp / "out3",
                          graph_path=self.tmp / "graph3.db")
        watcher.tick(self.messages[:20], write_report=False)
        before = json.loads((self.tmp / "state3" / "checkpoint.json").read_text(encoding="utf-8"))

        original = watcher.cfg.group["source"]["path"]
        watcher.cfg.group["source"]["path"] = "data/does_not_exist.jsonl"
        try:
            result = watcher.tick(None, write_report=False)
        finally:
            watcher.cfg.group["source"]["path"] = original
        after = json.loads((self.tmp / "state3" / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertIsNotNone(result.skipped)
        self.assertEqual(before["processed_total"], after["processed_total"])

    def test_tick_writes_report_when_scheduled(self):
        from wcm.watcher import Watcher

        watcher = Watcher(CFG, state_dir=self.tmp / "state4", out_dir=self.tmp / "out4",
                          report_every=1, graph_path=self.tmp / "graph4.db")
        result = watcher.tick(self.messages, write_report=True)
        self.assertIsNotNone(result.report_written)
        self.assertTrue(Path(result.report_written).exists())
        self.assertTrue((self.tmp / "out4" / "last_tick.md").exists())


if __name__ == "__main__":
    unittest.main()
