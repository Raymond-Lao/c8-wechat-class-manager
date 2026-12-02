"""End-to-end tests: the pipeline contract and the artifacts it promises.

If these pass, a reviewer can run three commands and see the same numbers as the
deliverables — which is the whole point of shipping a system instead of screenshots.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from helpers import ROOT, workspace_tmp, fresh_context, get_context
from wcm.config import Config
from wcm.util import read_json

CFG = Config(ROOT)


class PipelineContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def test_stages_all_ran(self):
        for stage in ("load", "classify", "link", "detect", "qa", "graph", "alerts"):
            self.assertIn(stage, self.ctx.timings)

    def test_messages_are_annotated(self):
        for msg in self.ctx.messages:
            self.assertIsNotNone(msg.intent)
            self.assertIsNotNone(msg.confidence)

    def test_now_is_last_message(self):
        self.assertEqual(self.ctx.now, self.ctx.messages[-1].timestamp)

    def test_summary_is_consistent(self):
        summary = self.ctx.summary()
        self.assertEqual(summary["messages"], len(self.ctx.messages))
        self.assertEqual(summary["submissions"]["total"], len(self.ctx.submissions))
        self.assertEqual(summary["qa"]["count"], len(self.ctx.qa_pairs))
        self.assertEqual(summary["graph"]["total_nodes"],
                         sum(summary["graph"]["nodes"].values()))

    def test_artifacts_written(self):
        tmp = Path(workspace_tmp("wcm-e2e"))
        ctx = fresh_context()
        try:
            paths = ctx.save(out_dir=str(tmp))
            for key in ("messages", "submissions", "qa", "alerts", "summary", "report", "graph"):
                self.assertTrue(Path(paths[key]).exists(), key)

            submissions = read_json(tmp / "submissions.json")
            self.assertIn("matrix", submissions)
            self.assertEqual(len(submissions["matrix"]["rows"]), 20)

            summary = read_json(tmp / "summary.json")
            self.assertEqual(summary["messages"], len(ctx.messages))

            report = read_json(tmp / "report_snapshot.json")
            self.assertIn("kpi", report)
            self.assertIn("completion", report)
        finally:
            ctx.store.close()

    def test_saved_messages_are_reloadable(self):
        from wcm.bridge import load_messages

        tmp = Path(workspace_tmp("wcm-e2e2"))
        ctx = fresh_context()
        try:
            paths = ctx.save(out_dir=str(tmp))
            reloaded = load_messages(Path(paths["messages"]))
            self.assertEqual(len(reloaded), len(ctx.messages))
            self.assertEqual(reloaded[0].msg_id, ctx.messages[0].msg_id)
        finally:
            ctx.store.close()

    def test_timings_are_fast_enough(self):
        total = sum(self.ctx.timings.values())
        self.assertLess(total, 5000, f"pipeline took {total} ms; expected < 5 s for 700 messages")


class RegressionSnapshotTest(unittest.TestCase):
    """Golden numbers: change them only with a deliberate, documented reason."""

    EXPECTED = {
        "messages": 705,
        "students": 20,
        "challenges": 8,
    }

    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def test_message_count(self):
        self.assertEqual(len(self.ctx.messages), self.EXPECTED["messages"])

    def test_detected_submissions_in_range(self):
        # grouping is window-based; a small drift is fine, a collapse is not
        self.assertGreaterEqual(len(self.ctx.submissions), 80)
        self.assertLessEqual(len(self.ctx.submissions), 110)

    def test_qa_pairs_in_range(self):
        self.assertGreaterEqual(len(self.ctx.qa_pairs), 20)
        self.assertLessEqual(len(self.ctx.qa_pairs), 45)

    def test_graph_size_in_range(self):
        counts = self.ctx.store.counts()
        self.assertGreaterEqual(counts["total_nodes"], 800)
        self.assertGreaterEqual(counts["total_edges"], 1300)


if __name__ == "__main__":
    unittest.main()
