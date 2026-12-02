"""Layer 1 tests — adapters, normalization, time-window extraction."""

from __future__ import annotations

import json
import unittest
from datetime import timedelta
from pathlib import Path

from helpers import ROOT, workspace_tmp
from wcm.bridge import (
    BridgeError, ChatlogSource, JsonlSource, WechatCliSource, annotate_senders,
    normalize,
)
from wcm.config import Config
from wcm.util import CST, parse_ts, write_jsonl


class NormalizeTest(unittest.TestCase):
    def test_chatlog_field_spelling(self):
        msg = normalize({
            "localId": 991,
            "time": "2026-10-20 09:30:00",
            "talker": "wx_u001",
            "senderName": "李瑞翔",
            "type": 1,
            "content": "C5 我提交了",
        })
        self.assertEqual(msg.msg_id, "991")
        self.assertEqual(msg.sender.nickname, "李瑞翔")
        self.assertEqual(msg.type, "text")
        self.assertEqual(msg.timestamp.hour, 9)

    def test_wechat_cli_epoch_millis(self):
        raw = {"createTime": 1792481400000, "sender": {"wxid": "wx_u002", "nickname": "张雨桐"},
               "msgType": 3, "attachment": "media/a.jpg"}
        msg = normalize(raw)
        self.assertEqual(msg.type, "image")
        self.assertEqual(msg.media_ref, "media/a.jpg")
        self.assertEqual(msg.sender.wechat_id, "wx_u002")

    def test_appmsg_link_is_parsed(self):
        blob = ("<msg><appmsg><title>GitHub 入门手册</title>"
                "<url>https://example.edu/git</url></appmsg></msg>")
        msg = normalize({"msg_id": "a", "timestamp": "2026-10-20T09:30:00+08:00",
                         "sender": "wx_u003", "type": 49, "content": blob})
        self.assertEqual(msg.type, "link")
        self.assertIn("GitHub 入门手册", msg.content)
        self.assertIn("https://example.edu/git", msg.content)

    def test_appmsg_file_without_url_is_file(self):
        blob = "<msg><appmsg><title>张三_C5_产出.md</title></appmsg></msg>"
        msg = normalize({"msg_id": "b", "timestamp": "2026-10-20T09:30:00+08:00",
                         "sender": "wx_u003", "type": 49, "content": blob})
        self.assertEqual(msg.type, "file")

    def test_system_and_voice_types(self):
        self.assertEqual(normalize({"msg_id": "c", "timestamp": "2026-10-20T09:30:00+08:00",
                                    "sender": "wx", "type": 10000, "content": "撤回"}).type, "system")
        self.assertEqual(normalize({"msg_id": "d", "timestamp": "2026-10-20T09:30:00+08:00",
                                    "sender": "wx", "type": 34, "media_ref": "a.silk"}).type, "voice")

    def test_missing_id_is_derived(self):
        msg = normalize({"timestamp": "2026-10-20T09:30:00+08:00", "sender": "wx",
                         "type": 1, "content": "hi"})
        self.assertTrue(msg.msg_id)

    def test_bad_record_raises(self):
        with self.assertRaises(BridgeError):
            normalize("not-a-dict")


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(workspace_tmp("wcm-bridge"))

    def _write(self, rows, name="msgs.jsonl"):
        path = self.tmp / name
        write_jsonl(path, rows)
        return path

    def test_jsonl_window_filter(self):
        rows = [
            {"msg_id": "1", "timestamp": "2026-10-01T10:00:00+08:00", "sender": "wx", "type": "text", "content": "old"},
            {"msg_id": "2", "timestamp": "2026-10-20T10:00:00+08:00", "sender": "wx", "type": "text", "content": "new"},
        ]
        src = JsonlSource(self._write(rows))
        got = src.fetch(since=parse_ts("2026-10-10T00:00:00+08:00"),
                        until=parse_ts("2026-10-30T00:00:00+08:00"))
        self.assertEqual([m.msg_id for m in got], ["2"])

    def test_jsonl_group_filter(self):
        rows = [
            {"msg_id": "1", "timestamp": "2026-10-20T10:00:00+08:00", "sender": "wx",
             "type": "text", "content": "a", "group": "Elite20"},
            {"msg_id": "2", "timestamp": "2026-10-20T10:00:00+08:00", "sender": "wx",
             "type": "text", "content": "b", "group": "Other"},
        ]
        src = JsonlSource(self._write(rows))
        self.assertEqual([m.msg_id for m in src.fetch(group="Elite20")], ["1"])

    def test_missing_file_raises(self):
        with self.assertRaises(BridgeError):
            JsonlSource(self.tmp / "nope.jsonl").fetch()

    def test_chatlog_unreachable_raises_with_hint(self):
        src = ChatlogSource("http://127.0.0.1:9", timeout=1)
        with self.assertRaises(BridgeError) as ctx:
            src.fetch(group="Elite20")
        self.assertIn("chatlog server", str(ctx.exception))

    def test_wechat_cli_missing_binary_raises(self):
        src = WechatCliSource("definitely-not-a-real-binary-xyz", timeout=5)
        with self.assertRaises(BridgeError):
            src.fetch(group="Elite20")


class SenderRoleTest(unittest.TestCase):
    def test_teacher_is_marked(self):
        cfg = Config(ROOT)
        msgs = [n for n in [normalize({"msg_id": "1", "timestamp": "2026-10-20T09:30:00+08:00",
                                       "sender": {"wechat_id": "wx_teacher_01", "nickname": "王老师"},
                                       "type": 1, "content": "通知"}),
                            normalize({"msg_id": "2", "timestamp": "2026-10-20T09:31:00+08:00",
                                       "sender": {"wechat_id": "wx_u001", "nickname": "李瑞翔"},
                                       "type": 1, "content": "收到"})]]
        annotate_senders(msgs, cfg)
        self.assertTrue(msgs[0].is_from_teacher)
        self.assertFalse(msgs[1].is_from_teacher)


class CorpusIntegrityTest(unittest.TestCase):
    def test_corpus_is_valid_and_large_enough(self):
        from wcm.bridge import load_messages
        from wcm.schema import validate_messages

        cfg = Config(ROOT)
        msgs = load_messages(cfg=cfg)
        self.assertGreaterEqual(len(msgs), 100)
        self.assertEqual(validate_messages(msgs), [])
        types = {m.type for m in msgs}
        self.assertGreaterEqual(len(types), 3)

    def test_corpus_timestamps_are_monotonic(self):
        from wcm.bridge import load_messages

        msgs = load_messages(cfg=Config(ROOT))
        self.assertEqual(msgs, sorted(msgs, key=lambda m: m.timestamp))


if __name__ == "__main__":
    unittest.main()
