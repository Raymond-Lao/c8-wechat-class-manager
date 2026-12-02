"""Typed domain objects and their validation rules.

The schemas here are the contract between layers: Layer 1 can only emit ``Message``,
Layer 2 annotates it with ``intent`` / ``challenge_ref``, Layer 3 persists graph
nodes derived from these objects, Layer 4 reads them.  Anything that crosses a layer
boundary is validated, so a malformed WeChat export fails loudly at the edge instead
of silently poisoning the graph.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Iterable

from .util import fmt_ts, parse_ts

MESSAGE_TYPES = ("text", "image", "file", "voice", "link", "system")

INTENTS = (
    "submission",
    "question",
    "answer",
    "discussion",
    "announcement",
    "resource",
    "social",
    "system",
)

INTENT_ZH = {
    "submission": "提交",
    "question": "提问",
    "answer": "回答",
    "discussion": "讨论",
    "announcement": "通知",
    "resource": "资源",
    "social": "闲聊",
    "system": "系统",
}

SUBMISSION_STATUS = ("received", "reviewing", "accepted", "needs_revision", "incomplete")

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


class SchemaError(ValueError):
    """Raised when a record cannot be coerced into the domain schema."""


def _check_ts(value: Any, label: str, errors: list[str]) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=parse_ts("1970-01-01T00:00:00+08:00").tzinfo)
    if not isinstance(value, str) or not _TS_RE.match(value):
        errors.append(f"{label}: expected ISO-8601 timestamp with offset, got {value!r}")
        return None
    try:
        return parse_ts(value)
    except ValueError:
        errors.append(f"{label}: unparsable timestamp {value!r}")
        return None


def stable_id(*parts: str, prefix: str = "") -> str:
    digest = hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]
    return f"{prefix}{digest}" if prefix else digest


@dataclass
class Sender:
    wechat_id: str
    nickname: str

    def to_dict(self) -> dict:
        return {"wechat_id": self.wechat_id, "nickname": self.nickname}

    @classmethod
    def from_dict(cls, data: Any) -> "Sender":
        if isinstance(data, str):
            return cls(wechat_id=data, nickname=data)
        if not isinstance(data, dict):
            raise SchemaError(f"sender must be a mapping, got {type(data).__name__}")
        wid = data.get("wechat_id") or data.get("id") or data.get("wxid") or ""
        nick = data.get("nickname") or data.get("name") or wid
        return cls(wechat_id=str(wid), nickname=str(nick))


@dataclass
class Message:
    """One group-chat message — the atomic unit every higher layer consumes."""

    msg_id: str
    timestamp: datetime
    sender: Sender
    type: str
    content: str = ""
    media_ref: str | None = None
    reply_to: str | None = None
    # --- Layer 2 annotations (None until classified) ---
    intent: str | None = None
    confidence: float | None = None
    classifier: str | None = None
    challenge_ref: str | None = None
    is_from_teacher: bool = False

    def to_dict(self) -> dict:
        return {
            "msg_id": self.msg_id,
            "timestamp": fmt_ts(self.timestamp),
            "sender": self.sender.to_dict(),
            "type": self.type,
            "content": self.content,
            "media_ref": self.media_ref,
            "reply_to": self.reply_to,
            "intent": self.intent,
            "confidence": None if self.confidence is None else round(float(self.confidence), 4),
            "classifier": self.classifier,
            "challenge_ref": self.challenge_ref,
            "is_from_teacher": self.is_from_teacher,
        }

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.msg_id:
            errors.append("msg_id: required")
        if not isinstance(self.timestamp, datetime):
            errors.append("timestamp: must be a datetime")
        if self.type not in MESSAGE_TYPES:
            errors.append(f"type: {self.type!r} not in {MESSAGE_TYPES}")
        if self.intent is not None and self.intent not in INTENTS:
            errors.append(f"intent: {self.intent!r} not in {INTENTS}")
        if self.confidence is not None and not 0.0 <= float(self.confidence) <= 1.0:
            errors.append(f"confidence: {self.confidence!r} outside [0,1]")
        if not self.sender.wechat_id:
            errors.append("sender.wechat_id: required")
        if self.type in ("file", "image", "voice") and not self.media_ref and not self.content:
            errors.append(f"{self.type}: needs media_ref or a content hint")
        return errors

    @classmethod
    def from_dict(cls, data: dict) -> "Message":
        errors: list[str] = []
        if not isinstance(data, dict):
            raise SchemaError("message must be a mapping")
        ts = _check_ts(data.get("timestamp"), "timestamp", errors)
        sender = Sender.from_dict(data.get("sender"))
        msg_type = str(data.get("type") or "text").lower()
        if msg_type not in MESSAGE_TYPES:
            errors.append(f"type: {msg_type!r} not in {MESSAGE_TYPES}")
        msg = cls(
            msg_id=str(data.get("msg_id") or stable_id(sender.wechat_id, data.get("timestamp", ""), data.get("content", ""))),
            timestamp=ts or parse_ts("1970-01-01T00:00:00+08:00"),
            sender=sender,
            type=msg_type,
            content=str(data.get("content") or ""),
            media_ref=data.get("media_ref"),
            reply_to=data.get("reply_to"),
            intent=data.get("intent"),
            confidence=data.get("confidence"),
            classifier=data.get("classifier"),
            challenge_ref=data.get("challenge_ref"),
            is_from_teacher=bool(data.get("is_from_teacher", False)),
        )
        if errors:
            raise SchemaError("; ".join(errors))
        return msg

    @property
    def text(self) -> str:
        """Content plus the file name, so one matcher sees both."""
        if self.media_ref and self.media_ref not in self.content:
            return f"{self.content} {self.media_ref}".strip()
        return self.content


@dataclass
class FileRef:
    name: str
    type: str = "file"
    size: int = 0
    path: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "type": self.type, "size": self.size, "path": self.path}


@dataclass
class Submission:
    """A detected challenge submission, plus its completeness verdict."""

    submission_id: str
    student_id: str
    student_name: str
    challenge_id: str
    timestamp: datetime
    files: list[FileRef] = field(default_factory=list)
    level_claimed: str = "Bronze"
    status: str = "received"
    source_msg_id: str = ""
    required_kinds: list[str] = field(default_factory=list)
    present_kinds: list[str] = field(default_factory=list)
    missing_kinds: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing_kinds

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["timestamp"] = fmt_ts(self.timestamp)
        payload["complete"] = self.complete
        return payload

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.status not in SUBMISSION_STATUS:
            errors.append(f"status: {self.status!r} not in {SUBMISSION_STATUS}")
        if not self.challenge_id:
            errors.append("challenge_id: required")
        if not self.files:
            errors.append("files: a submission needs at least one file")
        return errors


@dataclass
class QAPair:
    qa_id: str
    question_msg_id: str
    question: str
    asker_id: str
    asker_name: str
    asked_at: datetime
    answer_msg_id: str
    answer: str
    answerer_id: str
    answerer_name: str
    answered_at: datetime
    topic_tags: list[str] = field(default_factory=list)
    quality_score: float = 0.0
    challenge_ref: str | None = None

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["asked_at"] = fmt_ts(self.asked_at)
        payload["answered_at"] = fmt_ts(self.answered_at)
        payload["quality_score"] = round(float(self.quality_score), 3)
        payload["latency_minutes"] = int((self.answered_at - self.asked_at).total_seconds() // 60)
        return payload


@dataclass
class Alert:
    alert_id: str
    type: str
    severity: str
    subject: str
    message: str
    evidence: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: parse_ts("1970-01-01T00:00:00+08:00"))
    suggested_action: str = ""

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["created_at"] = fmt_ts(self.created_at)
        return payload


def validate_messages(messages: Iterable[Message]) -> list[str]:
    """Validate a stream; returns every problem instead of failing on the first."""
    problems: list[str] = []
    for idx, msg in enumerate(messages):
        for err in msg.validate():
            problems.append(f"message[{idx}] {msg.msg_id}: {err}")
    return problems


def dedupe_messages(messages: Iterable[Message]) -> list[Message]:
    """Drop duplicate ``msg_id``s, keeping the first occurrence, sorted by time."""
    seen: set[str] = set()
    unique: list[Message] = []
    for msg in sorted(messages, key=lambda m: m.timestamp):
        if msg.msg_id in seen:
            continue
        seen.add(msg.msg_id)
        unique.append(msg)
    return unique
