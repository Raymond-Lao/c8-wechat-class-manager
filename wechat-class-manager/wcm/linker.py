"""Layer 2b — challenge linker: which challenge (C1..C8) is this message about?

Three strategies, tried in order of precision:

1. **Attachment convention** — ``姓名_C5_产出.md`` is unambiguous, so a filename hit
   is trusted at 0.95.
2. **Explicit token** — a standalone ``C5`` / ``c5`` / ``C5B`` in the text (0.85).
3. **Signal keywords** — the per-challenge ``signal_keywords`` from
   ``config/challenges.yaml`` (0.55 for one hit, more for several).

If none fires, the message *inherits* the last explicit challenge within the
discussion window — because in a chat, "那个模板在哪" three minutes after a C4
question is a C4 message even though the speaker never types "C4".  Inheritance is
marked with a lower confidence so downstream code can tell evidence from context.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from .config import Config
from .schema import Message
from .util import get_logger

log = get_logger("wcm.linker")

_EXPLICIT = re.compile(r"(?<![A-Za-z0-9])[Cc]\s?([1-8])(?:\s?[A-Za-z](?![A-Za-z]))?")


@dataclass
class Link:
    msg_id: str
    challenge_id: str | None
    confidence: float
    method: str


class ChallengeLinker:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or Config()
        self.challenges = self.cfg.challenges["by_id"]
        self.window_minutes = int(self.cfg.routing.get("discussion_window_minutes", 30))
        # pre-compute a lowercase keyword table so matching is O(keywords), not O(n²)
        self.keywords: dict[str, list[str]] = {
            cid: [str(k).lower() for k in ch.get("signal_keywords", [])]
            for cid, ch in self.challenges.items()
        }

    def link_one(self, msg: Message, inherited: str | None, inherited_ts=None) -> Link:
        from .classifier import filename_kind  # local import avoids a cycle

        kind = filename_kind(msg)
        if kind:
            return Link(msg.msg_id, kind[0], 0.95, "filename")

        text = msg.text
        m = _EXPLICIT.search(text)
        if m:
            cid = f"C{int(m.group(1))}"
            if cid in self.challenges:
                return Link(msg.msg_id, cid, 0.85, "explicit")

        lowered = text.lower()
        best_cid, best_hits = None, 0
        for cid, words in self.keywords.items():
            hits = sum(1 for w in words if w and w in lowered)
            if hits > best_hits:
                best_cid, best_hits = cid, hits
        if best_cid and best_hits:
            confidence = min(0.9, 0.55 + 0.2 * (best_hits - 1))
            return Link(msg.msg_id, best_cid, confidence, "keyword")

        if inherited and inherited_ts is not None:
            gap = (msg.timestamp - inherited_ts).total_seconds() / 60
            if 0 <= gap <= self.window_minutes:
                return Link(msg.msg_id, inherited, 0.40, "inherited")

        return Link(msg.msg_id, None, 0.0, "none")

    def link_many(self, messages: Sequence[Message]) -> list[Link]:
        ordered = sorted(messages, key=lambda m: m.timestamp)
        links: list[Link] = []
        inherited: str | None = None
        inherited_ts = None
        for msg in ordered:
            link = self.link_one(msg, inherited, inherited_ts)
            links.append(link)
            msg.challenge_ref = link.challenge_id
            if link.challenge_id and link.method in ("filename", "explicit", "keyword"):
                inherited, inherited_ts = link.challenge_id, msg.timestamp
        linked = sum(1 for link in links if link.challenge_id)
        log.info("linked %d/%d messages to a challenge", linked, len(links))
        return links

    def stats(self, links: Sequence[Link]) -> dict:
        methods: dict[str, int] = {}
        by_challenge: dict[str, int] = {}
        for link in links:
            methods[link.method] = methods.get(link.method, 0) + 1
            if link.challenge_id:
                by_challenge[link.challenge_id] = by_challenge.get(link.challenge_id, 0) + 1
        return {
            "total": len(links),
            "linked": sum(1 for link in links if link.challenge_id),
            "methods": methods,
            "by_challenge": dict(sorted(by_challenge.items())),
        }
