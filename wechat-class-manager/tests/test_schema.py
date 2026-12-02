"""Schema contract tests: a malformed export must fail at the boundary."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from helpers import ROOT  # noqa: F401  (path bootstrap)
from wcm.schema import (
    MESSAGE_TYPES, Message, SchemaError, Sender, Submission, dedupe_messages,
    validate_messages,
)
from wcm.util import CST, parse_ts


class MessageSchemaTest(unittest.TestCase):
    def test_roundtrip_preserves_fields(self):
        msg = Message.from_dict({
            "msg_id": "m1",
            "timestamp": "2026-10-20T09:30:00+08:00",
            "sender": {"wechat_id": "wx_u001", "nickname": "李瑞翔"},
            "type": "text",
            "content": "hello",
            "challenge_ref": "C1",
        })
        payload = msg.to_dict()
        again = Message.from_dict(payload)
        self.assertEqual(again.msg_id, msg.msg_id)
        self.assertEqual(again.challenge_ref, "C1")
        self.assertEqual(again.timestamp, msg.timestamp)

    def test_missing_timestamp_is_rejected(self):
        with self.assertRaises(SchemaError):
            Message.from_dict({"msg_id": "x", "sender": "wx", "type": "text"})

    def test_bad_type_is_rejected(self):
        with self.assertRaises(SchemaError):
            Message.from_dict({"msg_id": "x", "timestamp": "2026-10-20T09:30:00+08:00",
                               "sender": "wx", "type": "video"})

    def test_validate_reports_every_problem(self):
        msg = Message(msg_id="", timestamp=datetime.now(tz=CST), sender=Sender("", ""),
                      type="file", content="", media_ref=None, intent="nope", confidence=2.0)
        problems = msg.validate()
        self.assertTrue(any("msg_id" in p for p in problems))
        self.assertTrue(any("intent" in p for p in problems))
        self.assertTrue(any("confidence" in p for p in problems))
        self.assertTrue(any("media_ref" in p for p in problems))

    def test_validate_messages_aggregates(self):
        good = Message.from_dict({"msg_id": "a", "timestamp": "2026-10-20T09:30:00+08:00",
                                  "sender": "wx", "type": "text", "content": "hi"})
        self.assertEqual(validate_messages([good]), [])

    def test_all_declared_types_accepted(self):
        for msg_type in MESSAGE_TYPES:
            payload = {"msg_id": f"t-{msg_type}", "timestamp": "2026-10-20T09:30:00+08:00",
                       "sender": "wx", "type": msg_type, "content": "x"}
            if msg_type in ("file", "image", "voice"):
                payload["media_ref"] = "a/b.jpg"
            Message.from_dict(payload)  # must not raise

    def test_text_includes_media_ref(self):
        msg = Message.from_dict({"msg_id": "f", "timestamp": "2026-10-20T09:30:00+08:00",
                                 "sender": "wx", "type": "file", "content": "C5",
                                 "media_ref": "群文件/张三_C5_产出.md"})
        self.assertIn("张三_C5_产出.md", msg.text)


class DedupeTest(unittest.TestCase):
    def _msg(self, msg_id, day):
        return Message(msg_id=msg_id, timestamp=parse_ts(f"2026-10-{day}T10:00:00+08:00"),
                       sender=Sender("wx", "n"), type="text", content="x")

    def test_dedupe_keeps_first_and_sorts(self):
        msgs = [self._msg("b", 21), self._msg("a", 20), self._msg("b", 22)]
        unique = dedupe_messages(msgs)
        self.assertEqual([m.msg_id for m in unique], ["a", "b"])
        self.assertEqual(unique[0].timestamp.day, 20)

    def test_submission_completeness_flag(self):
        sub = Submission(submission_id="s", student_id="S01", student_name="n",
                         challenge_id="C1", timestamp=parse_ts("2026-10-20T10:00:00+08:00"),
                         files=[], required_kinds=["产出"], present_kinds=["产出"],
                         missing_kinds=[])
        self.assertTrue(sub.complete)
        sub.missing_kinds = ["AI日志"]
        self.assertFalse(sub.complete)


if __name__ == "__main__":
    unittest.main()
