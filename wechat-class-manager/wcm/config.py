"""Configuration loading with a deliberately small YAML subset parser.

Why not PyYAML?  The whole point of this package is that a teacher's laptop can run
it with nothing but Python installed.  The config files only use a tiny YAML subset
(nested maps, lists of scalars, lists of maps, quoted strings, inline lists), so a
~90-line reader is enough and keeps ``pip install`` out of the critical path.

Supported: comments, ``key: value``, nesting by indentation, ``- item`` sequences,
``- key: value`` sequence items, inline ``[a, b]`` lists, ``true/false/null`` and
numbers.  Block scalars (``|`` / ``>``) are intentionally unsupported — configs must
stay data, not prose.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .util import project_root, read_json


class ConfigError(ValueError):
    """Raised when a config file is missing, malformed or internally inconsistent."""


_TRUE = {"true", "yes", "on"}
_FALSE = {"false", "no", "off"}
_NULL = {"null", "~", ""}


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment that is not inside quotes."""
    out, quote = [], None
    for ch in line:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            out.append(ch)
            continue
        if ch == "#":
            break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(token: str) -> Any:
    text = token.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1].replace("\\n", "\n")
    lowered = text.lower()
    if lowered in _NULL:
        return None
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return [] if not inner else [_scalar(part) for part in _split_inline(inner)]
    if text.startswith("{") and text.endswith("}"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            inner = text[1:-1].strip()
            if not inner:
                return {}
            out = {}
            for part in _split_inline(inner):
                key, _, value = part.partition(":")
                out[str(_scalar(key))] = _scalar(value)
            return out
    if re.fullmatch(r"[-+]?\d+", text):
        return int(text)
    if re.fullmatch(r"[-+]?\d*\.\d+", text):
        return float(text)
    return text


def _split_inline(text: str) -> list[str]:
    """Split an inline list on commas that are not inside quotes/brackets."""
    parts, buf, depth, quote = [], [], 0, None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in "[{":
            depth += 1
            buf.append(ch)
        elif ch in "]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def parse_yaml(text: str) -> Any:
    """Parse the supported YAML subset into plain Python objects."""
    tokens: list[tuple[int, str]] = []
    for line_no, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        if "\t" in stripped[:indent]:
            raise ConfigError(f"line {line_no}: tabs are not allowed for indentation")
        tokens.append((indent, stripped.strip()))

    if not tokens:
        return {}

    value, consumed = _parse_block(tokens, 0, tokens[0][0])
    if consumed != len(tokens):
        raise ConfigError(f"unexpected content at line offset {consumed}")
    return value


def _parse_block(tokens: list[tuple[int, str]], idx: int, indent: int) -> tuple[Any, int]:
    if idx >= len(tokens):
        return None, idx
    first_indent, first_text = tokens[idx]
    if first_indent != indent:
        raise ConfigError(f"bad indentation near {first_text!r}")
    if first_text.startswith("- ") or first_text == "-":
        return _parse_seq(tokens, idx, indent)
    return _parse_map(tokens, idx, indent)


def _parse_seq(tokens: list[tuple[int, str]], idx: int, indent: int) -> tuple[list, int]:
    items: list[Any] = []
    while idx < len(tokens) and tokens[idx][0] == indent and (
        tokens[idx][1].startswith("- ") or tokens[idx][1] == "-"
    ):
        _, text = tokens[idx]
        item_text = text[1:].strip()
        idx += 1
        if not item_text:
            if idx < len(tokens) and tokens[idx][0] > indent:
                value, idx = _parse_block(tokens, idx, tokens[idx][0])
                items.append(value)
            else:
                items.append(None)
            continue
        if ":" in item_text and not item_text.startswith(("'", '"', "[")):
            # "- key: value" opens an inline mapping item; subsequent sibling keys of
            # that item are indented deeper than the dash.
            sub = [(indent + 2, item_text)]
            child_indent = tokens[idx][0] if idx < len(tokens) else indent + 2
            while idx < len(tokens) and tokens[idx][0] > indent:
                sub.append((tokens[idx][0], tokens[idx][1]))
                idx += 1
            value, _ = _parse_map(sub, 0, indent + 2)
            items.append(value)
        else:
            items.append(_scalar(item_text))
    return items, idx


def _parse_map(tokens: list[tuple[int, str]], idx: int, indent: int) -> tuple[dict, int]:
    out: dict[str, Any] = {}
    while idx < len(tokens):
        line_indent, text = tokens[idx]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise ConfigError(f"bad indentation near {text!r}")
        if text.startswith("- "):
            break
        key, sep, rest = text.partition(":")
        if not sep:
            raise ConfigError(f"expected 'key: value' near {text!r}")
        key = key.strip().strip("'\"")
        rest = rest.strip()
        idx += 1
        if rest:
            out[key] = _scalar(rest)
            continue
        if idx < len(tokens) and tokens[idx][0] > indent:
            out[key], idx = _parse_block(tokens, idx, tokens[idx][0])
        elif idx < len(tokens) and tokens[idx][0] == indent and tokens[idx][1].startswith("- "):
            out[key], idx = _parse_seq(tokens, idx, indent)
        else:
            out[key] = None
    return out, idx


class Config:
    """Typed accessor over ``config/`` — challenges, group routing and course rules."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root else project_root()
        self.config_dir = self.root / "config"
        self._challenges: dict | None = None
        self._group: dict | None = None

    # -- loaders ---------------------------------------------------------
    def load_yaml(self, name: str) -> dict:
        path = self.config_dir / name
        if not path.exists():
            raise ConfigError(f"missing config file: {path}")
        try:
            data = parse_yaml(path.read_text(encoding="utf-8"))
        except ConfigError as exc:
            raise ConfigError(f"{path.name}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"{path.name}: top level must be a mapping")
        return data

    @property
    def challenges(self) -> dict:
        if self._challenges is None:
            raw = self.load_yaml("challenges.yaml")
            items = raw.get("challenges") or []
            by_id = {}
            for item in items:
                if not isinstance(item, dict) or "id" not in item:
                    raise ConfigError("challenges.yaml: every challenge needs an 'id'")
                item = dict(item)
                item.setdefault("name_cn", item["id"])
                item.setdefault("name_en", item["id"])
                item.setdefault("required_kinds", [])
                item.setdefault("signal_keywords", [item["id"]])
                item.setdefault("due_date", None)
                item.setdefault("level_target", "Bronze")
                by_id[item["id"]] = item
            raw["by_id"] = by_id
            self._challenges = raw
        return self._challenges

    @property
    def challenge_ids(self) -> list[str]:
        return list(self.challenges["by_id"].keys())

    def challenge(self, cid: str) -> dict:
        cid = normalize_challenge_id(cid, self.challenge_ids)
        if cid not in self.challenges["by_id"]:
            raise ConfigError(f"unknown challenge id: {cid}")
        return self.challenges["by_id"][cid]

    @property
    def group(self) -> dict:
        if self._group is None:
            raw = self.load_yaml("group_config.yaml")
            # WCM_STUDENTS lets a redacted corpus carry its own pseudonymised roster
            # without editing the committed config.
            students_file = os.environ.get("WCM_STUDENTS") or raw.get("students_file", "data/students.json")
            students = read_json(self.root / students_file, default=None)
            if students is None:
                raise ConfigError(f"missing student roster: {students_file}")
            raw["students"] = students
            raw["students_file"] = students_file
            raw.setdefault("group", {})
            raw.setdefault("routing", {})
            raw.setdefault("source", {})
            self._group = raw
        return self._group

    # -- derived helpers -------------------------------------------------
    @property
    def routing(self) -> dict:
        defaults = {
            "submission_window_hours": 48,
            "question_answer_window_hours": 72,
            "silent_days": 7,
            "deadline_warning_days": 3,
            "activity_drop_ratio": 0.5,
            "low_completion_threshold": 0.3,
        }
        defaults.update({k: v for k, v in (self.group.get("routing") or {}).items() if v is not None})
        return defaults

    @property
    def students(self) -> list[dict]:
        return list(self.group.get("students") or [])

    @property
    def teachers(self) -> list[dict]:
        override = os.environ.get("WCM_TEACHERS")
        if override:
            return list(read_json(self.root / override, default=[]) or [])
        return list(self.group.get("teachers") or [])

    def student_by_nickname(self, nickname: str) -> dict | None:
        target = (nickname or "").strip()
        for stu in self.students:
            if stu.get("nickname") == target or stu.get("wechat_id") == target:
                return stu
        # teacher nicknames appear as senders too
        for tea in self.teachers:
            if tea.get("nickname") == target or tea.get("wechat_id") == target:
                return tea
        return None

    def member_ids(self) -> set[str]:
        return {s["wechat_id"] for s in self.students}

    def validate(self) -> list[str]:
        """Return a list of human-readable problems (empty means the config is sane)."""
        problems: list[str] = []
        ids = self.challenge_ids
        if not ids:
            problems.append("challenges.yaml: no challenges configured")
        for cid, ch in self.challenges["by_id"].items():
            if not ch.get("signal_keywords"):
                problems.append(f"challenge {cid}: empty signal_keywords")
            for kind in ch.get("required_kinds") or []:
                if kind not in KNOWN_KINDS:
                    problems.append(f"challenge {cid}: unknown required kind {kind!r}")
        students = self.students
        if len(students) < 1:
            problems.append("students.json: roster is empty")
        seen = set()
        for stu in students:
            wid = stu.get("wechat_id")
            if not wid:
                problems.append(f"student {stu.get('nickname')!r}: missing wechat_id")
            elif wid in seen:
                problems.append(f"duplicate wechat_id: {wid}")
            seen.add(wid)
        return problems


# Deliverable "kinds" that the submission detector understands.  These mirror
# CHALLENGE.md §十 提交内容 so the naming convention is enforced, not guessed.
KNOWN_KINDS = (
    "proposal",
    "demo",
    "AI日志",
    "AI日志周",
    "拿来说明",
    "拿来更新",
    "AAR",
    "产出",
)

_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def normalize_challenge_id(raw: str, known: list[str] | None = None) -> str:
    """Normalize user input like ``c4``, ``C4B``, ``Ｃ４`` into the configured id.

    Sub-levels (``C4B``) collapse to their parent challenge (``C4``) unless the
    parent is not configured, in which case the raw upper-case form is returned.
    Full-width characters are folded first: Chinese IMEs produce them constantly.
    """
    text = (raw or "").strip().upper()
    text = text.translate(_FW_TO_ASCII)
    match = re.match(r"^C\s*([0-9]+)", text)
    if not match:
        return text
    candidate = f"C{int(match.group(1))}"
    if known and candidate in known:
        return candidate
    return candidate


# Full-width digits / letters that a Chinese IME inserts without the user noticing.
_FW_TO_ASCII = {ord(ch): ord(ascii_ch) for ch, ascii_ch in zip(
    "０１２３４５６７８９Ｃｃ　",
    "0123456789Cc ",
)}


def parse_cn_number(raw: str) -> int | None:
    """Parse ``3``, ``三`` or ``第十周`` style week numbers."""
    text = str(raw).strip()
    match = re.search(r"\d+", text)
    if match:
        return int(match.group())
    for char in text:
        if char in _CN_DIGITS:
            return _CN_DIGITS[char]
    return None
