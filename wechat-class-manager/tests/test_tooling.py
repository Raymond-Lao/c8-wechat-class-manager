"""Tooling tests — skill manifests, annotation/calibration, stress, redaction.

These cover the parts that make the project *usable by someone else*: can an agent
register the skills, can a teacher label 150 messages in Excel, does the system tell
the truth under degradation, and can a real export be shared safely.
"""

from __future__ import annotations

import csv
import json
import os
import unittest
from pathlib import Path

from helpers import ROOT, fresh_context, get_context, workspace_tmp
from wcm.annotate import calibrate, import_csv, sample
from wcm.classifier import Classifier, load_labels
from wcm.config import Config
from wcm.redact import Redactor, redact
from wcm.registry import SkillRegistry
from wcm.stress import run_stress
from wcm.util import read_jsonl

CFG = Config(ROOT)


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.registry = SkillRegistry(ROOT)

    def test_all_manifests_valid(self):
        problems = self.registry.validate()
        self.assertEqual(problems, [], msg=f"manifest problems: {problems}")

    def test_six_skills_discovered(self):
        skills = self.registry.load()
        self.assertEqual(len(skills), 6)
        self.assertEqual({s.name for s in skills},
                         {"wechat-bridge", "msg-classifier", "submission-tracker",
                          "qa-sink", "student-profile", "class-report"})

    def test_manifest_is_agent_ready(self):
        manifest = self.registry.manifest()
        self.assertEqual(manifest["count"], 6)
        for skill in manifest["skills"]:
            self.assertEqual(skill["entrypoint"]["command"][:3], ["python", "-m", "wcm.cli"])
            self.assertTrue(skill["triggers"])
            self.assertTrue(skill["boundaries"])
            self.assertEqual(skill["requires"]["packages"], [])

    def test_route_matches_natural_language(self):
        self.assertIn("submission-tracker", [name for name, _ in self.registry.route("C4 还有谁没交？")])
        self.assertIn("class-report", [name for name, _ in self.registry.route("生成班级周报")])

    def test_broken_manifest_is_reported(self):
        tmp = workspace_tmp("skills-bad")
        skills_dir = tmp / "skills" / "wrong-name"
        skills_dir.mkdir(parents=True)
        (skills_dir / "skill.json").write_text(json.dumps({
            "name": "different-name", "version": "1.0", "description": "too short",
            "module": "wcm.nope", "entrypoints": {"cli": []},
            "triggers": [], "capabilities": [], "boundaries": [],
            "requires": {"python": ">=99.0"},
        }), encoding="utf-8")
        problems = SkillRegistry(tmp).validate()
        joined = " ".join(problems)
        self.assertIn("directory name", joined)
        self.assertIn("not importable", joined)
        self.assertIn("triggers", joined)
        self.assertIn("Python >=", joined)


class AnnotateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def test_sample_writes_csv_with_blank_gold(self):
        tmp = workspace_tmp("annot")
        task = sample(self.ctx.messages, n=40, out_dir=tmp)
        path = Path(task.path)
        self.assertTrue(path.exists())
        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), task.count)
        self.assertTrue(all(row["gold_intent"] == "" for row in rows))
        self.assertTrue(all(row["predicted_intent"] for row in rows))
        self.assertGreaterEqual(len(task.by_intent), 5)

    def test_import_and_calibrate_roundtrip(self):
        tmp = workspace_tmp("annot2")
        task = sample(self.ctx.messages, n=30, out_dir=tmp)
        path = Path(task.path)
        with path.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        # pretend a human accepted the prediction for the first 20 rows and rejected the rest
        for idx, row in enumerate(rows):
            row["gold_intent"] = row["predicted_intent"] if idx < 20 else ""
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        labels_out = tmp / "labels.jsonl"
        result = import_csv(path, labels_out)
        self.assertEqual(result["imported"], 20)
        labels = {row["msg_id"]: row["intent"] for row in read_jsonl(labels_out)}
        report = calibrate(self.ctx.messages, labels)
        self.assertEqual(report.n, 20)
        self.assertGreater(report.accuracy, 0.9)
        self.assertIn("校准报告", report.markdown)

    def test_invalid_label_is_rejected(self):
        tmp = workspace_tmp("annot3")
        path = tmp / "bad.csv"
        path.write_text("msg_id,gold_intent\nm00001,not-an-intent\n", encoding="utf-8-sig")
        with self.assertRaises(ValueError):
            import_csv(path, tmp / "labels.jsonl")


class StressTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()

    def test_quick_suite_reports_three_experiments(self):
        labels = load_labels(ROOT / "data" / "labels.jsonl")
        from wcm.classifier import evaluate

        baseline = evaluate(self.ctx.messages, labels)
        complete = sum(1 for s in self.ctx.submissions if s.complete)
        report = run_stress(CFG, self.ctx.messages, labels, baseline["accuracy"], complete,
                            len(self.ctx.qa_pairs), quick=True)
        self.assertEqual(len(report["experiments"]), 3)
        for item in report["experiments"]:
            self.assertIn("baseline", item)
            self.assertIn("degraded", item)
            self.assertTrue(item["verdict"])
        self.assertIn("STRESS", report["markdown"])

    def test_filename_loss_is_measured_not_guessed(self):
        labels = load_labels(ROOT / "data" / "labels.jsonl")
        from wcm.classifier import evaluate

        baseline = evaluate(self.ctx.messages, labels)
        report = run_stress(CFG, self.ctx.messages, labels, baseline["accuracy"], 91, 30, quick=True)
        filename_loss = report["experiments"][0]
        self.assertLess(filename_loss["degraded"], filename_loss["baseline"])
        self.assertIn("设计选择", filename_loss["verdict"])


class RedactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = get_context()
        cls.tmp = workspace_tmp("redact")
        cls.result = redact(CFG, cls.ctx.messages, cls.tmp)

    def test_outputs_written(self):
        for name in ("messages.jsonl", "students.json", "teachers.json", "map.json", "README.md"):
            self.assertTrue((self.tmp / name).exists(), name)

    def test_aliases_are_consistent(self):
        redactor = Redactor(CFG)
        first = redactor.message(self.ctx.messages[0])[0]
        again = Redactor(CFG).message(self.ctx.messages[0])[0]
        self.assertEqual(first.sender.nickname, again.sender.nickname)

    def test_no_original_nickname_survives(self):
        rows = read_jsonl(self.tmp / "messages.jsonl")
        blob = json.dumps(rows, ensure_ascii=False)
        for stu in CFG.students:
            self.assertNotIn(stu["nickname"], blob)
            self.assertNotIn(stu["wechat_id"], blob)

    def test_pii_patterns_scrubbed(self):
        redactor = Redactor(CFG)
        msg = self.ctx.messages[0]
        dirty = type(msg)(msg_id="pii1", timestamp=msg.timestamp, sender=msg.sender,
                          type="text", content="电话 13812345678 邮箱 a@b.com 身份证 110101199001011234")
        cleaned, hits = redactor.message(dirty)
        self.assertIn("[手机号]", cleaned.content)
        self.assertIn("[邮箱]", cleaned.content)
        self.assertIn("[身份证]", cleaned.content)
        self.assertEqual(hits["phone"], 1)

    def test_roster_pseudonymised(self):
        roster = read_json(self.tmp / "students.json")
        self.assertEqual(len(roster), 20)
        self.assertTrue(all(row["nickname"].startswith("同学") for row in roster))
        self.assertTrue(all("skill_tags" not in row for row in roster))

    def test_utility_preserved(self):
        """The redacted corpus must still produce the same submissions."""
        os.environ["WCM_STUDENTS"] = str((self.tmp / "students.json").relative_to(ROOT))
        os.environ["WCM_TEACHERS"] = str((self.tmp / "teachers.json").relative_to(ROOT))
        try:
            from wcm import pipeline
            from wcm.bridge import load_messages

            messages = load_messages(self.tmp / "messages.jsonl", cfg=Config(ROOT))
            ctx = pipeline.run(cfg=Config(ROOT), messages=messages, graph_path=str(self.tmp / "g.db"))
            try:
                self.assertEqual(len(ctx.submissions), len(self.ctx.submissions))
                self.assertEqual(sum(1 for s in ctx.submissions if s.complete),
                                 sum(1 for s in self.ctx.submissions if s.complete))
            finally:
                ctx.store.close()
        finally:
            del os.environ["WCM_STUDENTS"]
            del os.environ["WCM_TEACHERS"]


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
