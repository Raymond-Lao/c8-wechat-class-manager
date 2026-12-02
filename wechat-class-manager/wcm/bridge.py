"""Layer 1 — transport bridge: local WeChat export -> normalized message stream.

Design rule: the bridge never *interprets* a message.  It only moves bytes from a
source (JSONL export, chatlog HTTP API, wechat-cli subprocess) into one schema.  All
intent/meaning lives in Layer 2, which keeps adapters swappable: when WeChat changes
its database format, only this file changes.

Three adapters ship in the box:

* ``jsonl``       — a JSONL file (produced by ``chatlog``, ``wechat-cli`` or our own
                    ``data/gen_demo.py``); this is the default and the tested path.
* ``chatlog``     — sjzar/chatlog local HTTP API (Windows/macOS, keeps the DB decrypted
                    in memory and serves it over 127.0.0.1).
* ``wechat-cli``  — freestylefly/wechat-cli subprocess (Linux/macOS, CLI-first).

Every adapter returns *raw* dicts; ``normalize()`` maps the known field spellings onto
:class:`wcm.schema.Message`.  Unknown extras are preserved in ``raw`` for debugging.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence

from .config import Config
from .schema import Message, Sender, dedupe_messages, stable_id, validate_messages
from .util import CST, ensure_dir, fmt_ts, get_logger, parse_ts, project_root, read_jsonl, write_json, write_jsonl

log = get_logger("wcm.bridge")

# WeChat's numeric message types (from the protobuf/db enums used by every exporter).
_WECHAT_TYPE_MAP = {
    1: "text",
    3: "image",
    34: "voice",
    37: "social",  # friend request
    42: "text",  # contact card
    43: "image",  # video, treated as media
    47: "image",  # sticker
    48: "system",  # location
    49: "file",  # app message: file / link / mini-program
    50: "system",  # voip
    10000: "system",
    10002: "system",
}


class BridgeError(RuntimeError):
    """A source could not be read (missing file, API down, bad export)."""


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------
def _coerce_ts(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=CST)
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e12:  # milliseconds
            number /= 1000.0
        return datetime.fromtimestamp(number, tz=CST)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d{10,13}", text):
            number = float(text)
            if number > 1e12:
                number /= 1000.0
            return datetime.fromtimestamp(number, tz=CST)
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(text, pattern).replace(tzinfo=CST)
            except ValueError:
                continue
        return parse_ts(text)
    raise BridgeError(f"cannot interpret timestamp {value!r}")


def _coerce_type(value: Any, content: str, media_ref: str | None) -> str:
    if isinstance(value, str):
        lowered = value.lower()
        if lowered in ("text", "image", "file", "voice", "link", "system"):
            return lowered
        if lowered in ("app", "appmsg"):
            return "link" if "http" in content else "file"
        if lowered.isdigit():
            value = int(lowered)
        else:
            return "file" if media_ref else "text"
    if isinstance(value, int):
        mapped = _WECHAT_TYPE_MAP.get(value)
        if mapped == "file" and "http" in content and "<appmsg" not in content:
            return "link"
        return mapped or "text"
    return "text"


_APPMSG_TITLE = re.compile(r"<title>(.*?)</title>", re.S)
_APPMSG_URL = re.compile(r"<url>(.*?)</url>", re.S)


def _parse_appmsg(content: str) -> tuple[str, str | None]:
    """Extract (readable text, url) from a WeChat ``<appmsg>`` blob."""
    if "<appmsg" not in content:
        return content, None
    title_text: str | None = None
    link: str | None = None
    # 1) structural parse first — it handles namespaces and multi-line payloads
    try:
        root = ET.fromstring(content if content.strip().startswith("<") else f"<root>{content}</root>")
        node = root.find(".//appmsg")
        if node is not None:
            title_node = node.find("title")
            url_node = node.find("url")
            if title_node is not None and title_node.text:
                title_text = title_node.text.strip()
            if url_node is not None and url_node.text:
                link = url_node.text.strip()
    except ET.ParseError:
        pass
    # 2) regex fallback for truncated blobs that only keep the head of the XML
    if not title_text:
        m = _APPMSG_TITLE.search(content)
        if m:
            title_text = m.group(1).strip()
    if not link:
        m = _APPMSG_URL.search(content)
        if m:
            link = m.group(1).strip()
    return title_text or "[app message]", link or None


def normalize(raw: dict, default_group: str | None = None) -> Message:
    """Map one raw export record onto the canonical :class:`Message` schema.

    Accepts the field spellings used by chatlog (``time``/``talker``/``isSelf``),
    wechat-cli (``createTime``/``sender``/``msgType``) and plain JSONL exports.
    """
    if not isinstance(raw, dict):
        raise BridgeError(f"record is not an object: {type(raw).__name__}")

    sender_raw = raw.get("sender") or raw.get("from") or raw.get("talker") or raw.get("senderName") or {}
    if isinstance(sender_raw, dict):
        sender = Sender(
            wechat_id=str(sender_raw.get("wechat_id") or sender_raw.get("id") or sender_raw.get("wxid") or sender_raw.get("userName") or ""),
            nickname=str(sender_raw.get("nickname") or sender_raw.get("name") or sender_raw.get("displayName") or ""),
        )
    else:
        sender = Sender(wechat_id=str(sender_raw), nickname=str(raw.get("senderName") or sender_raw))

    if not sender.wechat_id:
        sender = Sender(wechat_id=str(raw.get("talker") or raw.get("wxid") or "unknown"), nickname=sender.nickname or "unknown")
    if not sender.nickname:
        sender.nickname = sender.wechat_id

    timestamp = _coerce_ts(
        raw.get("timestamp")
        or raw.get("createTime")
        or raw.get("time")
        or raw.get("ts")
        or raw.get("create_time")
    )

    content = raw.get("content", raw.get("text", raw.get("msg", "")))
    content = "" if content is None else str(content)
    media_ref = raw.get("media_ref") or raw.get("attachment") or raw.get("file") or raw.get("mediaPath")

    if "<appmsg" in content:
        content, link = _parse_appmsg(content)
        if link and not media_ref:
            media_ref = None
        if link and "http" not in content:
            content = f"{content} {link}".strip()

    msg_type = _coerce_type(raw.get("type", raw.get("msgType", raw.get("msg_type", 1))), content, media_ref)

    msg_id = raw.get("msg_id") or raw.get("localId") or raw.get("msgSvrId") or raw.get("id") or raw.get("strId")
    if not msg_id:
        msg_id = stable_id(sender.wechat_id, fmt_ts(timestamp), content[:40], prefix="auto_")

    return Message(
        msg_id=str(msg_id),
        timestamp=timestamp,
        sender=sender,
        type=msg_type,
        content=content,
        media_ref=str(media_ref) if media_ref else None,
        reply_to=str(raw["reply_to"]) if raw.get("reply_to") or raw.get("quoteMsgId") else None,
    )


def annotate_senders(messages: Sequence[Message], cfg: Config) -> None:
    """Mark teacher/assistant messages in place.

    Announcement detection depends on *who* spoke, and the WeChat export carries no
    roles — so roles come from the roster, with a nickname fallback.
    """
    teacher_ids = {t["wechat_id"] for t in cfg.teachers}
    teacher_names = {t.get("nickname") for t in cfg.teachers}
    for msg in messages:
        msg.is_from_teacher = msg.sender.wechat_id in teacher_ids or msg.sender.nickname in teacher_names


# ---------------------------------------------------------------------------
# Adapters
# ---------------------------------------------------------------------------
class SourceAdapter:
    name = "base"

    def fetch(self, group: str | None = None, since: datetime | None = None, until: datetime | None = None) -> list[Message]:
        raise NotImplementedError

    def describe(self) -> str:
        return self.name


class JsonlSource(SourceAdapter):
    """Read a JSONL export (one JSON object per line)."""

    name = "jsonl"

    def __init__(self, path: str | Path, group_field: str = "group") -> None:
        self.path = Path(path)
        self.group_field = group_field

    def fetch(self, group=None, since=None, until=None) -> list[Message]:
        if not self.path.exists():
            raise BridgeError(f"message file not found: {self.path}")
        out: list[Message] = []
        for row in read_jsonl(self.path):
            record_group = row.get(self.group_field) or row.get("talkerName") or row.get("room_name")
            if group and record_group and group not in str(record_group):
                continue
            msg = normalize(row, default_group=group)
            if since and msg.timestamp < since:
                continue
            if until and msg.timestamp > until:
                continue
            out.append(msg)
        return out


class ChatlogSource(SourceAdapter):
    """sjzar/chatlog local HTTP API (``GET /api/v1/chatlog``)."""

    name = "chatlog"

    def __init__(self, base_url: str = "http://127.0.0.1:5030", timeout: int = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def fetch(self, group=None, since=None, until=None) -> list[Message]:
        if not group:
            raise BridgeError("chatlog adapter needs a group name or chatroom id")
        since = since or (datetime.now(tz=CST) - timedelta(days=7))
        until = until or datetime.now(tz=CST)
        query = urllib.parse.urlencode(
            {
                "talker": group,
                "time": since.strftime("%Y-%m-%d"),
                "limit": 5000,
                "format": "json",
            }
        )
        url = f"{self.base_url}/api/v1/chatlog?{query}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise BridgeError(
                f"chatlog API unreachable at {self.base_url} ({exc}). "
                "Start it with: chatlog server --addr 127.0.0.1:5030"
            ) from exc
        rows = payload.get("messages") or payload.get("data") or []
        return [normalize(row, default_group=group) for row in rows]


class WechatCliSource(SourceAdapter):
    """freestylefly/wechat-cli subprocess: ``wechat-cli export --group ... --json``."""

    name = "wechat-cli"

    def __init__(self, binary: str = "wechat-cli", timeout: int = 180) -> None:
        self.binary = binary
        self.timeout = timeout

    def fetch(self, group=None, since=None, until=None) -> list[Message]:
        if not group:
            raise BridgeError("wechat-cli adapter needs a group name")
        since = since or (datetime.now(tz=CST) - timedelta(days=7))
        cmd = [
            self.binary,
            "export",
            "--group",
            group,
            "--start",
            since.strftime("%Y-%m-%d"),
        ]
        if until:
            cmd += ["--end", until.strftime("%Y-%m-%d")]
        cmd += ["--json"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout, encoding="utf-8")
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise BridgeError(
                f"wechat-cli failed ({exc}). Install: pipx install wechat-cli, then `wechat-cli init`."
            ) from exc
        if proc.returncode != 0:
            raise BridgeError(f"wechat-cli exited {proc.returncode}: {proc.stderr.strip()[:400]}")
        try:
            rows = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise BridgeError("wechat-cli did not return JSON; check its output format") from exc
        if isinstance(rows, dict):
            rows = rows.get("messages", [])
        return [normalize(row, default_group=group) for row in rows]


def build_source(cfg: Config, override: str | None = None) -> SourceAdapter:
    """Pick an adapter from ``WCM_SOURCE`` / ``--source`` / ``config/source.type``."""
    source_cfg = cfg.group.get("source") or {}
    kind = (override or os.environ.get("WCM_SOURCE") or source_cfg.get("type") or "jsonl").lower()
    if kind == "jsonl":
        raw_path = os.environ.get("WCM_MESSAGES") or source_cfg.get("path") or "data/messages.jsonl"
        path = Path(raw_path)
        if not path.is_absolute():
            path = project_root() / path
        return JsonlSource(path)
    if kind == "chatlog":
        return ChatlogSource(os.environ.get("WCM_CHATLOG_API") or source_cfg.get("chatlog_api", "http://127.0.0.1:5030"))
    if kind in ("wechat-cli", "wechat_cli", "wechatcli"):
        return WechatCliSource(os.environ.get("WCM_WECHAT_CLI") or source_cfg.get("wechat_cli_bin", "wechat-cli"))
    raise BridgeError(f"unknown source type {kind!r}; expected jsonl | chatlog | wechat-cli")


# ---------------------------------------------------------------------------
# Public pipeline step
# ---------------------------------------------------------------------------
def extract(
    group: str,
    days: int = 7,
    output: str | Path = "data/messages.jsonl",
    source: str | None = None,
    cfg: Config | None = None,
    until: datetime | None = None,
) -> dict:
    """Fetch, normalize, dedupe and persist a message stream; return a summary."""
    cfg = cfg or Config()
    adapter = build_source(cfg, source)
    until = until or datetime.now(tz=CST)
    since = until - timedelta(days=days)
    log.info("extracting group=%r days=%d source=%s", group, days, adapter.name)

    messages = adapter.fetch(group=group, since=since, until=until)
    messages = dedupe_messages(messages)
    annotate_senders(messages, cfg)

    problems = validate_messages(messages)
    if problems:
        head = "; ".join(problems[:5])
        raise BridgeError(f"{len(problems)} invalid message(s): {head}")

    out_path = Path(output)
    if not out_path.is_absolute():
        out_path = project_root() / out_path
    ensure_dir(out_path.parent)
    write_jsonl(out_path, [m.to_dict() for m in messages])

    summary = {
        "source": adapter.name,
        "group": group,
        "days": days,
        "window": {"since": fmt_ts(since), "until": fmt_ts(until)},
        "count": len(messages),
        "by_type": _count_by(messages, lambda m: m.type),
        "by_sender": _count_by(messages, lambda m: m.sender.nickname),
        "output": str(out_path),
        "first": fmt_ts(messages[0].timestamp) if messages else None,
        "last": fmt_ts(messages[-1].timestamp) if messages else None,
    }
    log.info("wrote %d messages -> %s", len(messages), out_path)
    return summary


def _count_by(messages: Iterable[Message], key) -> dict:
    counts: dict[str, int] = {}
    for msg in messages:
        k = str(key(msg))
        counts[k] = counts.get(k, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def load_messages(path: str | Path | None = None, cfg: Config | None = None) -> list[Message]:
    """Load a previously normalized stream (the read path every other layer uses)."""
    cfg = cfg or Config()
    if path is None:
        raw_path = os.environ.get("WCM_MESSAGES") or (cfg.group.get("source") or {}).get("path") or "data/messages.jsonl"
        path = Path(raw_path)
    path = Path(path)
    if not path.is_absolute():
        path = project_root() / path
    if not path.exists():
        raise BridgeError(f"no message stream at {path}; run `python -m wcm.cli bridge` first")
    messages = [Message.from_dict(row) for row in read_jsonl(path)]
    return sorted(messages, key=lambda m: m.timestamp)


def save_messages(messages: Iterable[Message], path: str | Path) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = project_root() / p
    return write_jsonl(p, [m.to_dict() for m in messages])
