"""Layer 2c — submission detector and completeness gate.

A submission in WeChat is not one message: a student uploads 产出, then AI日志, then
拿来说明, minutes apart, sometimes across midnight.  So detection is a *grouping*
problem:

    file messages -> group by (student, challenge) inside a rolling window
                  -> union of deliverable kinds
                  -> compare against config required_kinds
                  -> status = received | incomplete

The completeness gate is the feature teachers actually asked for: "他没交" is rarely
true, "他交了产出但没交 AI 日志" is the actionable fact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Sequence

from .classifier import filename_kind
from .config import Config
from .schema import FileRef, Message, Submission
from .util import fmt_ts, get_logger, slugify, truncate

log = get_logger("wcm.detector")


@dataclass
class Claim:
    """A student *said* they submitted but attached nothing we could see."""

    student_id: str
    student_name: str
    challenge_id: str
    msg_id: str
    timestamp: datetime
    text: str

    def to_dict(self) -> dict:
        return {
            "student_id": self.student_id,
            "student_name": self.student_name,
            "challenge_id": self.challenge_id,
            "msg_id": self.msg_id,
            "timestamp": fmt_ts(self.timestamp),
            "text": truncate(self.text, 60),
        }


class SubmissionDetector:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or Config()
        self.window = timedelta(hours=float(self.cfg.routing.get("submission_window_hours", 48)))
        self.window_hours = int(self.window.total_seconds() // 3600)
        self.students = {s["wechat_id"]: s for s in self.cfg.students}
        self.by_nickname = {s["nickname"]: s for s in self.cfg.students}

    # -- identity --------------------------------------------------------
    def resolve_student(self, msg: Message) -> dict | None:
        stu = self.students.get(msg.sender.wechat_id)
        if stu:
            return stu
        return self.by_nickname.get(msg.sender.nickname)

    # -- detection -------------------------------------------------------
    def detect(self, messages: Sequence[Message]) -> tuple[list[Submission], list[Claim]]:
        ordered = sorted(messages, key=lambda m: m.timestamp)
        groups: dict[tuple[str, str], list[tuple[Message, str]]] = {}
        claims: list[Claim] = []

        for msg in ordered:
            if msg.type == "file" or msg.media_ref:
                kind = filename_kind(msg)
                if not kind:
                    continue
                cid, deliverable = kind
                if cid not in self.cfg.challenges["by_id"]:
                    continue
                stu = self.resolve_student(msg)
                if not stu:
                    log.debug("unmapped sender %r on %s", msg.sender.nickname, msg.msg_id)
                    continue
                groups.setdefault((stu["student_id"], cid), []).append((msg, deliverable))

            elif msg.intent == "submission" and msg.challenge_ref:
                stu = self.resolve_student(msg)
                if stu:
                    claims.append(Claim(stu["student_id"], stu["nickname"], msg.challenge_ref,
                                        msg.msg_id, msg.timestamp, msg.content))

        submissions: list[Submission] = []
        for (student_id, cid), items in groups.items():
            items.sort(key=lambda pair: pair[0].timestamp)
            batch: list[tuple[Message, str]] = []
            batch_start: datetime | None = None
            for msg, deliverable in items:
                if batch_start is None or msg.timestamp - batch_start <= self.window:
                    batch.append((msg, deliverable))
                    batch_start = batch_start or msg.timestamp
                else:
                    submissions.append(self._build(student_id, cid, batch))
                    batch, batch_start = [(msg, deliverable)], msg.timestamp
            if batch:
                submissions.append(self._build(student_id, cid, batch))

        submissions.sort(key=lambda s: (s.challenge_id, s.timestamp))
        log.info("detected %d submissions (%d incomplete) and %d claims",
                 len(submissions), sum(1 for s in submissions if not s.complete), len(claims))
        return submissions, claims

    def _build(self, student_id: str, cid: str, batch: list[tuple[Message, str]]) -> Submission:
        stu = next(s for s in self.cfg.students if s["student_id"] == student_id)
        challenge = self.cfg.challenges["by_id"][cid]
        required = list(challenge.get("required_kinds") or [])
        present = sorted({deliverable for _, deliverable in batch})
        missing = [kind for kind in required if kind not in present]
        files = [
            FileRef(
                name=str(msg.media_ref).replace("\\", "/").rsplit("/", 1)[-1],
                type=msg.type,
                size=int(msg.content.__len__() * 12),  # placeholder size until the adapter reports it
                path=str(msg.media_ref),
            )
            for msg, _ in batch
        ]
        submission = Submission(
            submission_id=f"sub_{student_id}_{cid}_{batch[0][0].timestamp:%Y%m%d%H%M}",
            student_id=student_id,
            student_name=stu["nickname"],
            challenge_id=cid,
            timestamp=batch[0][0].timestamp,
            files=files,
            level_claimed=challenge.get("level_target", "Bronze"),
            status="incomplete" if missing else "received",
            source_msg_id=batch[0][0].msg_id,
            required_kinds=required,
            present_kinds=present,
            missing_kinds=missing,
        )
        log.debug("submission %s %s files=%s missing=%s", student_id, cid, present, missing)
        return submission

    # -- reporting -------------------------------------------------------
    def matrix(self, submissions: Sequence[Submission]) -> dict:
        """Student × challenge coverage table: what the teacher really wants to see."""
        cids = self.cfg.challenge_ids
        rows = []
        for stu in self.cfg.students:
            row = {"student_id": stu["student_id"], "student_name": stu["nickname"]}
            done = 0
            for cid in cids:
                found = [s for s in submissions if s.student_id == stu["student_id"] and s.challenge_id == cid]
                if not found:
                    row[cid] = "—"
                elif any(s.complete for s in found):
                    row[cid] = "✅"
                    done += 1
                else:
                    row[cid] = "⚠️"
            row["complete_count"] = done
            row["completion_rate"] = round(done / len(cids), 3) if cids else 0.0
            rows.append(row)
        return {
            "challenges": cids,
            "rows": rows,
            "legend": {"✅": "完整提交", "⚠️": "文件不齐或仅部分提交", "—": "未提交"},
        }

    def missing_report(self, submissions: Sequence[Submission], cid: str | None = None) -> list[dict]:
        """Who has not submitted (or submitted incompletely) for a challenge."""
        targets = [cid] if cid else self.cfg.challenge_ids
        out: list[dict] = []
        for target in targets:
            challenge = self.cfg.challenges["by_id"][target]
            for stu in self.cfg.students:
                found = [s for s in submissions if s.student_id == stu["student_id"] and s.challenge_id == target]
                if not found:
                    out.append({
                        "challenge_id": target,
                        "student_id": stu["student_id"],
                        "student_name": stu["nickname"],
                        "state": "missing",
                        "detail": "no submission at all",
                        "due_date": challenge.get("due_date"),
                    })
                elif not any(s.complete for s in found):
                    missing = sorted({k for s in found for k in s.missing_kinds})
                    out.append({
                        "challenge_id": target,
                        "student_id": stu["student_id"],
                        "student_name": stu["nickname"],
                        "state": "incomplete",
                        "detail": "missing " + ", ".join(missing),
                        "due_date": challenge.get("due_date"),
                    })
        return out

    def unmatched_claims(self, claims: Sequence[Claim], submissions: Sequence[Submission]) -> list[Claim]:
        """Claims with no file submission for the same (student, challenge) near them."""
        out = []
        for claim in claims:
            near = [
                s for s in submissions
                if s.student_id == claim.student_id and s.challenge_id == claim.challenge_id
                and abs((s.timestamp - claim.timestamp).total_seconds()) <= self.window.total_seconds()
            ]
            if not near:
                out.append(claim)
        return out

    def summary(self, submissions: Sequence[Submission]) -> dict:
        by_challenge: dict[str, dict] = {}
        total_students = len(self.cfg.students)
        for cid in self.cfg.challenge_ids:
            found = [s for s in submissions if s.challenge_id == cid]
            complete = [s for s in found if s.complete]
            by_challenge[cid] = {
                "submissions": len(found),
                "complete": len(complete),
                "incomplete": len(found) - len(complete),
                "coverage": round(len(complete) / total_students, 3) if total_students else 0.0,
            }
        return {
            "total": len(submissions),
            "complete": sum(1 for s in submissions if s.complete),
            "incomplete": sum(1 for s in submissions if not s.complete),
            "by_challenge": by_challenge,
            "students": total_students,
        }
