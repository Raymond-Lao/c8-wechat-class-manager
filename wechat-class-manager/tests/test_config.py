"""Config layer tests — the YAML subset parser and semantic validation.

The parser exists so the tool installs with zero dependencies; that makes it our code,
which makes it our tests.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from helpers import ROOT, workspace_tmp
from wcm.config import Config, ConfigError, normalize_challenge_id, parse_cn_number, parse_yaml


class YamlSubsetTest(unittest.TestCase):
    def test_scalars(self):
        data = parse_yaml("a: 1\nb: 2.5\nc: true\nd: null\ne: 'quoted string'\nf: plain")
        self.assertEqual(data, {"a": 1, "b": 2.5, "c": True, "d": None,
                                "e": "quoted string", "f": "plain"})

    def test_inline_list_and_comment(self):
        data = parse_yaml("tags: [a, b, c]  # trailing comment\n# whole line\nx: y")
        self.assertEqual(data["tags"], ["a", "b", "c"])
        self.assertEqual(data["x"], "y")

    def test_nested_map(self):
        data = parse_yaml("group:\n  name: Elite20\n  size: 21\nrouting:\n  days: 7\n")
        self.assertEqual(data["group"]["name"], "Elite20")
        self.assertEqual(data["routing"]["days"], 7)

    def test_sequence_of_scalars(self):
        data = parse_yaml("students:\n  - a\n  - b\n")
        self.assertEqual(data["students"], ["a", "b"])

    def test_sequence_of_maps(self):
        text = ("challenges:\n"
                "  - id: C1\n"
                "    name_cn: 翻译\n"
                "    required_kinds: [产出, AI日志]\n"
                "  - id: C2\n"
                "    name_cn: 论文\n")
        data = parse_yaml(text)
        self.assertEqual(len(data["challenges"]), 2)
        self.assertEqual(data["challenges"][0]["name_cn"], "翻译")
        self.assertEqual(data["challenges"][1]["id"], "C2")

    def test_comment_inside_quotes_kept(self):
        data = parse_yaml('a: "x # y"\n')
        self.assertEqual(data["a"], "x # y")

    def test_bad_indentation_raises(self):
        with self.assertRaises(ConfigError):
            parse_yaml("a:\n     b: 1\n  c: 2\n")

    def test_missing_colon_raises(self):
        with self.assertRaises(ConfigError):
            parse_yaml("just some text\n")


class ConfigSemanticsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(ROOT)

    def test_challenges_loaded(self):
        self.assertEqual(self.cfg.challenge_ids, [f"C{i}" for i in range(1, 9)])

    def test_challenge_defaults_filled(self):
        ch = self.cfg.challenge("C1")
        for key in ("name_cn", "name_en", "due_date", "level_target", "required_kinds", "signal_keywords"):
            self.assertIn(key, ch)

    def test_challenge_lookup_normalizes_input(self):
        self.assertEqual(self.cfg.challenge("c4b")["id"], "C4")

    def test_unknown_challenge_raises(self):
        with self.assertRaises(ConfigError):
            self.cfg.challenge("C99")

    def test_roster_loaded(self):
        self.assertEqual(len(self.cfg.students), 20)
        self.assertEqual(len(self.cfg.teachers), 2)

    def test_validate_is_clean(self):
        self.assertEqual(self.cfg.validate(), [])

    def test_validate_catches_duplicate_ids(self):
        cfg = Config(ROOT)
        cfg._group = dict(cfg.group)
        cfg._group["students"] = list(cfg.group["students"]) + [dict(cfg.group["students"][0])]
        problems = cfg.validate()
        self.assertTrue(any("duplicate" in p for p in problems))

    def test_validate_catches_unknown_required_kind(self):
        cfg = Config(ROOT)
        cfg._challenges = None
        challenges = cfg.challenges
        challenges["by_id"]["C1"]["required_kinds"] = ["not-a-kind"]
        problems = cfg.validate()
        self.assertTrue(any("unknown required kind" in p for p in problems))

    def test_missing_config_file_error(self):
        cfg = Config(ROOT)
        cfg.config_dir = workspace_tmp("wcm-config")
        with self.assertRaises(ConfigError):
            cfg.load_yaml("challenges.yaml")

    def test_routing_defaults(self):
        routing = self.cfg.routing
        self.assertEqual(routing["silent_days"], 7)
        self.assertEqual(routing["submission_window_hours"], 48)

    def test_member_ids(self):
        self.assertEqual(len(self.cfg.member_ids()), 20)

    def test_student_lookup(self):
        self.assertEqual(self.cfg.student_by_nickname("李瑞翔")["student_id"], "S01")
        self.assertIsNone(self.cfg.student_by_nickname("不存在的人"))


class HelperTest(unittest.TestCase):
    def test_normalize_challenge_id(self):
        known = ["C1", "C2", "C3"]
        self.assertEqual(normalize_challenge_id("c2", known), "C2")
        self.assertEqual(normalize_challenge_id("C2B", known), "C2")
        self.assertEqual(normalize_challenge_id("Ｃ３", known), "C3")

    def test_parse_cn_number(self):
        self.assertEqual(parse_cn_number("第三周"), 3)
        self.assertEqual(parse_cn_number("W12"), 12)
        self.assertIsNone(parse_cn_number("week"))


if __name__ == "__main__":
    unittest.main()
