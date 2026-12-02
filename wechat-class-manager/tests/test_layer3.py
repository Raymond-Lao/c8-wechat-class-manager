"""Layer 3 tests — property graph invariants and the natural-language router."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from helpers import ROOT, workspace_tmp, fresh_context, get_context
from wcm.config import Config
from wcm.graph import GraphStore, build_graph, node_id

CFG = Config(ROOT)


class GraphStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(workspace_tmp("wcm-graph")) / "g.db"
        self.store = GraphStore(self.tmp)

    def tearDown(self):
        self.store.close()

    def test_upsert_node_is_idempotent(self):
        first = self.store.upsert_node("Student", "wx_u001", {"nickname": "李瑞翔"})
        second = self.store.upsert_node("Student", "wx_u001", {"major": "CS"})
        self.assertEqual(first, second)
        node = self.store.get_node(first)
        self.assertEqual(node.props["nickname"], "李瑞翔")  # merge, not replace
        self.assertEqual(node.props["major"], "CS")

    def test_upsert_edge_is_unique(self):
        self.store.upsert_node("Student", "a")
        self.store.upsert_node("Challenge", "C1")
        self.store.upsert_edge("PROGRESSED_TO", "student:a", "challenge:C1", {"since": "x"})
        self.store.upsert_edge("PROGRESSED_TO", "student:a", "challenge:C1", {"since": "y"})
        edges = self.store.edges_from("student:a", "PROGRESSED_TO")
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["props"]["since"], "y")

    def test_unknown_types_rejected(self):
        with self.assertRaises(ValueError):
            self.store.upsert_node("Teacher", "x")
        with self.assertRaises(ValueError):
            self.store.upsert_edge("LOVES", "a", "b")

    def test_traversal_in_and_out(self):
        self.store.upsert_node("Student", "a")
        self.store.upsert_node("Student", "b")
        self.store.upsert_edge("MENTORED", "student:b", "student:a")
        self.assertEqual([n.key for n in self.store.neighbors("student:a", "MENTORED", "in")], ["b"])
        self.assertEqual([n.key for n in self.store.neighbors("student:b", "MENTORED", "out")], ["a"])

    def test_meta_roundtrip(self):
        self.store.set_meta("last_timestamp", "2026-12-01T10:00:00+08:00")
        self.assertEqual(self.store.get_meta("last_timestamp"), "2026-12-01T10:00:00+08:00")
        self.assertIsNone(self.store.get_meta("missing"))

    def test_export_is_valid_json(self):
        self.store.upsert_node("Student", "a", {"nickname": "张三"})
        path = self.store.export_json(self.tmp.parent / "export.json")
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(len(payload["nodes"]), 1)
        self.assertIn("edges", payload)


class BuiltGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.store = cls.ctx.store

    def test_has_20_students_and_8_challenges(self):
        self.assertEqual(len(self.store.nodes_of_type("Student")), 20)
        self.assertEqual(len(self.store.nodes_of_type("Challenge")), 8)

    def test_every_message_is_a_node(self):
        self.assertEqual(len(self.store.nodes_of_type("Message")), len(self.ctx.messages))

    def test_submission_edges_wired(self):
        subs = self.store.nodes_of_type("Submission")
        self.assertTrue(subs)
        for node in subs[:5]:
            self.assertTrue(self.store.edges_to(node.id, "SUBMITTED"))
            self.assertTrue(self.store.edges_from(node.id, "OF_CHALLENGE"))

    def test_qa_edges_wired(self):
        pairs = self.store.nodes_of_type("QAPair")
        self.assertTrue(pairs)
        asked = sum(len(self.store.edges_to(node.id, "ASKED")) for node in pairs)
        self.assertGreaterEqual(asked, 10)

    def test_mentored_edge_only_between_students(self):
        rows = self.store.conn.execute("SELECT src, dst FROM edges WHERE type='MENTORED'").fetchall()
        for row in rows:
            self.assertTrue(row["src"].startswith("student:"))
            self.assertTrue(row["dst"].startswith("student:"))

    def test_rebuild_is_idempotent(self):
        ctx = fresh_context()
        try:
            first = ctx.store.counts()
            ctx2 = fresh_context()
            second = ctx2.store.counts()
            ctx2.store.close()
            self.assertEqual(first["total_nodes"], second["total_nodes"])
            self.assertEqual(first["total_edges"], second["total_edges"])
        finally:
            ctx.store.close()

    def test_full_text_search(self):
        hits = self.store.search_messages("GitHub")
        self.assertTrue(hits)


class QueryRouterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def ask(self, question):
        return self.ctx.ask(question)

    def test_missing_route(self):
        answer = self.ask("C4 还有谁没交？")
        self.assertEqual(answer.intent, "missing")
        self.assertTrue(answer.data["rows"])
        self.assertTrue(all(row["challenge"] == "C4" for row in answer.data["rows"]))

    def test_student_submissions_route(self):
        answer = self.ask("张雨桐提交了哪些挑战？")
        self.assertEqual(answer.intent, "student_submissions")
        self.assertEqual(answer.data["student"], "张雨桐")
        self.assertTrue(answer.data["submissions"])

    def test_active_route_with_window(self):
        answer = self.ask("最近 14 天谁最活跃？")
        self.assertEqual(answer.intent, "active")
        self.assertEqual(answer.data["days"], 14)
        self.assertLessEqual(len(answer.data["ranking"]), 5)

    def test_faq_route_extracts_topic(self):
        answer = self.ask("关于 GitHub 的常见问题有哪些？")
        self.assertEqual(answer.intent, "faq")
        self.assertEqual(answer.data["topic"], "GitHub")
        self.assertTrue(answer.data["pairs"])

    def test_completion_route(self):
        answer = self.ask("各挑战完成率是多少？")
        self.assertEqual(answer.intent, "completion")
        self.assertEqual(len(answer.data["rows"]), 8)

    def test_profile_route(self):
        answer = self.ask("李瑞翔的画像")
        self.assertEqual(answer.intent, "profile")
        self.assertIn("messages", answer.data)

    def test_risk_route(self):
        answer = self.ask("现在谁需要重点关注？")
        self.assertEqual(answer.intent, "risk")
        self.assertIsInstance(answer.data["rows"], list)

    def test_status_route(self):
        answer = self.ask("这周班级状态如何？")
        self.assertEqual(answer.intent, "status")
        self.assertGreater(answer.data["messages"], 0)

    def test_unknown_question_returns_help(self):
        answer = self.ask("帮我写一首关于春天的诗")
        self.assertEqual(answer.intent, "help")
        self.assertIn("支持的问题类型", answer.text)

    def test_demo_covers_at_least_five_intents(self):
        answers = [self.ask(q) for q in __import__("wcm.query", fromlist=["QueryEngine"]).QueryEngine.DEMO_QUESTIONS]
        intents = {a.intent for a in answers}
        self.assertGreaterEqual(len(intents), 5)
        self.assertNotIn("help", intents)

    def test_answers_are_markdown_and_nonempty(self):
        for question in ("C1 还有谁没交？", "最近一周谁最活跃？", "各挑战完成率是多少？"):
            self.assertGreater(len(self.ask(question).text), 20)


if __name__ == "__main__":
    unittest.main()
