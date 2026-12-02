"""Small utilities shared by every layer: paths, JSONL I/O, time handling, logging.

Deliberately dependency-free.  Every function that touches the filesystem takes an
explicit base directory so the package can be driven from tests, from the CLI and
from an agent runtime without global state.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

# Asia/Shanghai is a fixed +08:00 offset with no DST since 1991, so a fixed
# timezone keeps the tool correct without pulling in tzdata.
CST = timezone(timedelta(hours=8))

DEFAULT_TIMEZONE = "Asia/Shanghai"


def get_logger(name: str = "wcm", level: int | None = None) -> logging.Logger:
    """Return a process-wide logger with a compact, greppable format."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(level or os.environ.get("WCM_LOG_LEVEL", "INFO"))
        logger.propagate = False
    if level is not None:
        logger.setLevel(level)
    return logger


def parse_ts(value: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp (``Z`` or ``+08:00``) into an aware datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=CST)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ValueError(f"unparsable timestamp: {value!r}") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=CST)


def fmt_ts(dt: datetime) -> str:
    """Render a datetime the way the WeChat export does: second precision, +08:00."""
    return dt.astimezone(CST).isoformat(timespec="seconds")


def utc_now() -> datetime:
    return datetime.now(tz=CST)


def day_key(dt: datetime) -> str:
    return dt.astimezone(CST).strftime("%Y-%m-%d")


def week_start(dt: datetime) -> datetime:
    """Monday 00:00 of the week containing ``dt`` (local +08:00)."""
    local = dt.astimezone(CST)
    monday = local - timedelta(days=local.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


def read_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str | Path, payload: Any, indent: int = 2) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    tmp.replace(p)
    return p


def read_jsonl(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    rows: list[dict] = []
    with p.open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{p}:{line_no}: invalid JSONL row ({exc})") from exc
    return rows


def iter_jsonl(path: str | Path) -> Iterator[dict]:
    yield from read_jsonl(path)


def write_jsonl(path: str | Path, rows: Iterable[dict]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False))
            fh.write("\n")
    tmp.replace(p)
    return p


def write_text(path: str | Path, text: str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        if not text.endswith("\n"):
            fh.write("\n")
    tmp.replace(p)
    return p


def slugify(text: str, fallback: str = "item") -> str:
    """ASCII-safe short id fragment; keeps CJK readable when possible."""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(text).strip()).strip("-")
    return cleaned[:48] or fallback


def truncate(text: str, limit: int = 80) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def project_root() -> Path:
    """Repository root (the directory that contains ``wcm/`` and ``data/``)."""
    return Path(__file__).resolve().parent.parent


def rel(path: str | Path, root: str | Path | None = None) -> str:
    """Path relative to the project root, posix-style, for portable logs."""
    base = Path(root) if root else project_root()
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path)
