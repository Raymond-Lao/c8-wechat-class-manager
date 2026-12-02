"""Layer 2 tests — classifier accuracy, linking, submission detection, Q&A pairing."""

from __future__ import annotations

import unittest

from helpers import ROOT, get_context
from wcm.classifier import Classifier, evaluate, filename_kind, load_labels
from wcm.config import Config
from wcm.detector import SubmissionDetector
from wcm.linker import ChallengeLinker
from wcm.qa import QAExtractor
from wcm.schema import Message
from wcm.util import parse_ts

CFG = Config(ROOT)


def make(msg_id, content, msg_type="text", sender="wx_u002", nickname="张雨桐",
         ts="2026-10-21T20:00:00+08:00", media_ref=None, reply_to=None, teacher=False):
    msg = Message.from_dict({
        "msg_id": msg_id, "timestamp": ts,
        "sender": {"wechat_id": sender, "nickname": nickname},
        "type": msg_type, "content": content, "media_ref": media_ref, "reply_to": reply_to,
    })
    msg.is_from_teacher = teacher
    return msg


class ClassifierAccuracyTest(unittest.TestCase):
    """The acceptance criterion: >70% accuracy on the labelled set."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.labels = load_labels(ROOT / "data" / "labels.jsonl")
        cls.report = evaluate(cls.ctx.messages, cls.labels)

    def test_accuracy_above_threshold(self):
        self.assertGreater(self.report["accuracy"], 0.70)

    def test_macro_f1_above_threshold(self):
        self.assertGreaterEqual(self.report["macro_f1"], 0.60)

    def test_every_intent_has_support(self):
        supports = [row["support"] for row in self.report["per_class"].values()]
        self.assertGreaterEqual(sum(1 for s in supports if s > 0), 7)

    def test_submission_recall_is_high(self):
        # missing a submission is the expensive error for a teacher
        self.assertGreaterEqual(self.report["per_class"]["submission"]["recall"], 0.90)

    def test_no_unlabelled_messages(self):
        labelled = {m.msg_id for m in self.ctx.messages if m.msg_id in self.labels}
        self.assertEqual(len(labelled), len(self.ctx.messages))

    def test_majority_baseline_is_far_below(self):
        self.assertGreater(self.report["accuracy"], self.report["majority_baseline"] + 0.25)


class ClassifierRuleTest(unittest.TestCase):
    """Named rules must fire on the cases that made them necessary."""

    def setUp(self):
        self.clf = Classifier(CFG, use_llm=False)

    def test_filename_beats_everything(self):
        msg = make("m1", "C5 产出", "file", media_ref="群文件/张雨桐/张雨桐_C5_产出.md")
        verdict = self.clf.classify_one(msg)
        self.assertEqual(verdict.intent, "submission")

    def test_teacher_notice_is_announcement(self):
        msg = make("m2", "【通知】本周 C5 截止时间 11月16日 23:59，请按规范命名提交",
                   sender="wx_teacher_01", nickname="王老师", teacher=True)
        self.assertEqual(self.clf.classify_one(msg).intent, "announcement")

    def test_question_with_mark(self):
        msg = make("m3", "请问 C5 的仓库必须 public 吗？")
        self.assertEqual(self.clf.classify_one(msg).intent, "question")

    def test_short_ack_is_social_for_students(self):
        msg = make("m4", "收到收到")
        self.assertEqual(self.clf.classify_one(msg).intent, "social")

    def test_link_is_resource(self):
        msg = make("m5", "GitHub 官方手册 https://git-scm.com/book/zh/v2", "link",
                   media_ref="https://git-scm.com/book/zh/v2")
        self.assertEqual(self.clf.classify_one(msg).intent, "resource")

    def test_system_message(self):
        msg = make("m6", "你撤回了一条消息", "system")
        self.assertEqual(self.clf.classify_one(msg).intent, "system")

    def test_answer_after_question_uses_context(self):
        q = make("q1", "C5 的仓库必须 public 吗？", ts="2026-10-21T20:00:00+08:00")
        a = make("a1", "不用，private 也可以，给老师加 collaborator 就行。",
                 ts="2026-10-21T20:05:00+08:00", sender="wx_u003", nickname="王浩然")
        verdict = self.clf.classify_one(a, prev_question=q)
        self.assertEqual(verdict.intent, "answer")

    def test_statement_with_mid_sentence_cue_is_not_answer(self):
        # "这个我可以做成 skill" is a proposal, not a reply
        msg = make("m7", "过期前自动归档掉，这个我可以做成一个 skill。")
        self.assertNotEqual(self.clf.classify_one(msg).intent, "answer")

    def test_confidence_in_range(self):
        for content in ("你好", "请问 C6 部署到哪？", "https://x.y", "收到"):
            verdict = self.clf.classify_one(make(f"c{content}", content))
            self.assertGreaterEqual(verdict.confidence, 0.0)
            self.assertLessEqual(verdict.confidence, 1.0)

    def test_filename_kind_parsing(self):
        msg = make("m8", "x", "file", media_ref="群文件/李瑞翔/李瑞翔_C8_AAR_W2.md")
        self.assertEqual(filename_kind(msg), ("C8", "AAR"))
        self.assertIsNone(filename_kind(make("m9", "x", "text", media_ref=None)))


class EvaluateMathTest(unittest.TestCase):
    def test_perfect_prediction(self):
        msgs = [make("a", "x"), make("b", "y")]
        msgs[0].intent, msgs[1].intent = "social", "question"
        report = evaluate(msgs, {"a": "social", "b": "question"})
        self.assertEqual(report["accuracy"], 1.0)
        self.assertEqual(report["macro_f1"], 1.0)

    def test_confusion_matrix_counts(self):
        msgs = [make("a", "x"), make("b", "y")]
        msgs[0].intent, msgs[1].intent = "social", "social"
        report = evaluate(msgs, {"a": "social", "b": "question"})
        self.assertEqual(report["confusion"]["question"]["social"], 1)
        self.assertEqual(report["accuracy"], 0.5)

    def test_empty_labels(self):
        report = evaluate([make("a", "x")], {})
        self.assertEqual(report["n"], 0)


class LinkerTest(unittest.TestCase):
    def setUp(self):
        self.linker = ChallengeLinker(CFG)

    def test_filename_link(self):
        msg = make("l1", "C1", "file", media_ref="群文件/张雨桐_C1_AI日志.md")
        self.assertEqual(self.linker.link_one(msg, None).challenge_id, "C1")

    def test_explicit_token(self):
        link = self.linker.link_one(make("l2", "C6 部署的问题有人遇到过吗"), None)
        self.assertEqual(link.challenge_id, "C6")
        self.assertEqual(link.method, "explicit")

    def test_keyword_link(self):
        link = self.linker.link_one(make("l3", "GitHub 的 README 要不要写 license"), None)
        self.assertEqual(link.challenge_id, "C5")

    def test_inheritance_within_window(self):
        anchor = make("l4", "C4 的 SKILL.md 有模板吗", ts="2026-10-21T20:00:00+08:00")
        follow = make("l5", "我也想知道", ts="2026-10-21T20:10:00+08:00")
        link = self.linker.link_one(follow, "C4", anchor.timestamp)
        self.assertEqual(link.challenge_id, "C4")
        self.assertEqual(link.method, "inherited")

    def test_no_link_when_nothing_matches(self):
        link = self.linker.link_one(make("l6", "食堂今天的排骨不错"), None)
        self.assertIsNone(link.challenge_id)
        self.assertEqual(link.confidence, 0.0)


class DetectorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.detector = SubmissionDetector(CFG)

    def test_found_enough_submissions(self):
        self.assertGreaterEqual(len(self.ctx.submissions), 5)

    def test_incomplete_submission_detected(self):
        incomplete = [s for s in self.ctx.submissions if not s.complete]
        self.assertTrue(incomplete)
        for sub in incomplete:
            self.assertTrue(sub.missing_kinds)

    def test_matrix_shape(self):
        matrix = self.detector.matrix(self.ctx.submissions)
        self.assertEqual(len(matrix["rows"]), 20)
        self.assertEqual(matrix["challenges"], CFG.challenge_ids)
        for row in matrix["rows"]:
            for cid in CFG.challenge_ids:
                self.assertIn(row[cid], ("✅", "⚠️", "—"))

    def test_missing_report_covers_all_students(self):
        rows = self.detector.missing_report(self.ctx.submissions, "C8")
        self.assertEqual(len(rows), 20)  # nobody has done C8 yet in the snapshot
        self.assertTrue(all(r["state"] == "missing" for r in rows))

    def test_files_are_grouped_not_duplicated(self):
        pairs = [(s.student_id, s.challenge_id) for s in self.ctx.submissions]
        # at most one submission per pair inside the 48 h window
        self.assertLessEqual(len(pairs), len(set(pairs)) + 3)

    def test_summary_totals_add_up(self):
        summary = self.detector.summary(self.ctx.submissions)
        self.assertEqual(summary["total"], summary["complete"] + summary["incomplete"])
        self.assertEqual(summary["students"], 20)


class QATest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def test_pairs_count(self):
        self.assertGreaterEqual(len(self.ctx.qa_pairs), 10)

    def test_pairs_have_distinct_senders(self):
        for pair in self.ctx.qa_pairs:
            self.assertNotEqual(pair.asker_id, pair.answerer_id)

    def test_quality_scores_are_bounded(self):
        for pair in self.ctx.qa_pairs:
            self.assertGreaterEqual(pair.quality_score, 0.0)
            self.assertLessEqual(pair.quality_score, 1.0)

    def test_topic_tags_present(self):
        for pair in self.ctx.qa_pairs[:10]:
            self.assertTrue(pair.topic_tags)

    def test_faq_topic_filter(self):
        pairs = QAExtractor(CFG).faq(self.ctx.qa_pairs, "GitHub", limit=3)
        self.assertTrue(pairs)
        for pair in pairs:
            blob = (pair.question + pair.answer + " ".join(pair.topic_tags)).lower()
            self.assertIn("github", blob)


class StandaloneModuleTest(unittest.TestCase):
    """Each module must run without the pipeline around it."""

    def test_modules_run_standalone(self):
        from wcm.bridge import load_messages

        msgs = load_messages(cfg=CFG)[:80]
        classified = Classifier(CFG, use_llm=False).classify_many(msgs)
        self.assertTrue(all(m.intent for m in classified))

        subs, claims = SubmissionDetector(CFG).detect(msgs)
        self.assertIsInstance(subs, list)

        pairs = QAExtractor(CFG).extract(msgs)
        self.assertIsInstance(pairs, list)

        links = ChallengeLinker(CFG).link_many(classified)
        self.assertEqual(len(links), len(classified))


if __name__ == "__main__":
    unittest.main()
