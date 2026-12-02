"""Layer 4a — alert engine: turn state into the three sentences a teacher needs.

Five independent rules, each with a threshold in ``config/group_group.yaml → routing``
so a teacher can tune noise without touching code:

    deadline_soon      due within N days and no complete submission      (per student)
    overdue            due date passed, still missing                    (per student)
    silent_student     no message for N days                             (per student)
    claimed_no_file    "我交了" in chat, but no file arrived             (per student)
    low_completion     challenge coverage below X%                       (per challenge)
    activity_drop      this week < ratio × 4-week average                (per student)

Alerts are *evidence-bearing*: each carries the numbers that triggered it, so the
report can justify itself and the teacher can discount a false positive in one glance.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Sequence

from .config import Config
from .detector import Claim
from .schema import Alert, Message, Submission
from .util import CST, fmt_ts, get_logger, parse_ts, truncate

log = get_logger("wcm.alerts")

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


class AlertEngine:
    def __init__(self, cfg: Config | None = None, now: datetime | None = None) -> None:
        self.cfg = cfg or Config()
        self.routing = self.cfg.routing
        self.now = now or datetime.now(tz=CST)

    # -- rules -----------------------------------------------------------
    def _deadline_alerts(self, submissions: Sequence[Submission]) -> list[Alert]:
        warning_days = int(self.routing.get("deadline_warning_days", 3))
        alerts: list[Alert] = []
        for cid in self.cfg.challenge_ids:
            ch = self.cfg.challenges["by_id"][cid]
            due_raw = ch.get("due_date")
            if not due_raw:
                continue
            due = parse_ts(f"{due_raw}T23:59:59+08:00")
            days_left = (due - self.now).total_seconds() / 86400
            if days_left > warning_days:
                continue
            for stu in self.cfg.students:
                subs = [s for s in submissions if s.student_id == stu["student_id"] and s.challenge_id == cid]
                if any(s.complete for s in subs):
                    continue
                if days_left >= 0:
                    alerts.append(Alert(
                        alert_id=f"deadline_soon:{stu['student_id']}:{cid}",
                        type="deadline_soon",
                        severity="high" if days_left <= 1 else "medium",
                        subject=f"{stu['nickname']} / {cid}",
                        message=f"{cid}（{ch['name_cn']}）还有 {days_left:.1f} 天截止，{stu['nickname']} 尚未完整提交",
                        evidence={"challenge": cid, "student": stu["nickname"], "due": due_raw,
                                  "days_left": round(days_left, 2),
                                  "submitted_kinds": sorted({k for s in subs for k in s.present_kinds})},
                        created_at=self.now,
                        suggested_action=f"私信提醒 {stu['nickname']} 补齐 {cid} 的 " +
                                         ("、".join(ch.get("required_kinds", [])) or "交付物"),
                    ))
                else:
                    overdue_days = -days_left
                    if overdue_days > 30:
                        continue
                    alerts.append(Alert(
                        alert_id=f"overdue:{stu['student_id']}:{cid}",
                        type="overdue",
                        severity="high",
                        subject=f"{stu['nickname']} / {cid}",
                        message=f"{cid} 已逾期 {overdue_days:.0f} 天，{stu['nickname']} 仍无完整提交",
                        evidence={"challenge": cid, "student": stu["nickname"], "due": due_raw,
                                  "overdue_days": round(overdue_days, 1)},
                        created_at=self.now,
                        suggested_action="登记补交，或在周会上说明处理方式",
                    ))
        return alerts

    def _silent_alerts(self, messages: Sequence[Message]) -> list[Alert]:
        silent_days = int(self.routing.get("silent_days", 7))
        last_seen: dict[str, datetime] = {}
        for msg in messages:
            key = msg.sender.wechat_id
            if key not in last_seen or msg.timestamp > last_seen[key]:
                last_seen[key] = msg.timestamp
        alerts: list[Alert] = []
        for stu in self.cfg.students:
            last = last_seen.get(stu["wechat_id"])
            if last is None:
                days = 999
            else:
                days = (self.now - last).days
            if days < silent_days:
                continue
            alerts.append(Alert(
                alert_id=f"silent_student:{stu['student_id']}",
                type="silent_student",
                severity="medium" if days < silent_days * 2 else "high",
                subject=stu["nickname"],
                message=(f"{stu['nickname']} 已 {days} 天没有发言" if last else f"{stu['nickname']} 从未在群里发言"),
                evidence={"student": stu["nickname"], "last_spoke": fmt_ts(last) if last else None,
                          "silent_days": days, "threshold": silent_days},
                created_at=self.now,
                suggested_action="先私信确认是否遇到困难，避免公开点名",
            ))
        return alerts

    def _low_completion_alerts(self, submissions: Sequence[Submission]) -> list[Alert]:
        threshold = float(self.routing.get("low_completion_threshold", 0.3))
        total = len(self.cfg.students) or 1
        alerts: list[Alert] = []
        for cid in self.cfg.challenge_ids:
            ch = self.cfg.challenges["by_id"][cid]
            due_raw = ch.get("due_date")
            if not due_raw:
                continue
            due = parse_ts(f"{due_raw}T23:59:59+08:00")
            if due > self.now:
                continue  # still open: a low rate is expected, not an anomaly
            complete = {s.student_id for s in submissions if s.challenge_id == cid and s.complete}
            coverage = len(complete) / total
            if coverage >= threshold:
                continue
            alerts.append(Alert(
                alert_id=f"low_completion:{cid}",
                type="low_completion",
                severity="high" if coverage < threshold / 2 else "medium",
                subject=cid,
                message=f"{cid}（{ch['name_cn']}）完成率仅 {coverage:.0%}，低于阈值 {threshold:.0%}",
                evidence={"challenge": cid, "coverage": round(coverage, 3),
                          "complete": len(complete), "total": total, "threshold": threshold},
                created_at=self.now,
                suggested_action="排查是交付门槛过高还是命名规范没说清",
            ))
        return alerts

    def _claim_alerts(self, claims: Sequence[Claim], submissions: Sequence[Submission]) -> list[Alert]:
        from .detector import SubmissionDetector

        detector = SubmissionDetector(self.cfg)
        unmatched = detector.unmatched_claims(claims, submissions)
        alerts: list[Alert] = []
        for claim in unmatched:
            alerts.append(Alert(
                alert_id=f"claimed_no_file:{claim.student_id}:{claim.challenge_id}:{claim.msg_id}",
                type="claimed_no_file",
                severity="medium",
                subject=f"{claim.student_name} / {claim.challenge_id}",
                message=f"{claim.student_name} 在群里说已提交 {claim.challenge_id}，但没有检测到附件",
                evidence={"student": claim.student_name, "challenge": claim.challenge_id,
                          "msg_id": claim.msg_id, "text": truncate(claim.text, 60)},
                created_at=self.now,
                suggested_action="回一句「麻烦重新发一次文件」，通常是把文件发给助教邮箱了",
            ))
        return alerts

    def _activity_drop_alerts(self, messages: Sequence[Message]) -> list[Alert]:
        ratio = float(self.routing.get("activity_drop_ratio", 0.5))
        week_start = self.now - timedelta(days=7)
        base_start = self.now - timedelta(days=35)
        alerts: list[Alert] = []
        for stu in self.cfg.students:
            this_week = sum(1 for m in messages
                            if m.sender.wechat_id == stu["wechat_id"] and m.timestamp >= week_start)
            base = [m for m in messages
                    if m.sender.wechat_id == stu["wechat_id"] and base_start <= m.timestamp < week_start]
            baseline = len(base) / 4 if base else 0
            if baseline < 3:
                continue
            if this_week >= baseline * ratio:
                continue
            alerts.append(Alert(
                alert_id=f"activity_drop:{stu['student_id']}",
                type="activity_drop",
                severity="medium",
                subject=stu["nickname"],
                message=f"{stu['nickname']} 本周发言 {this_week} 条，仅为前四周均值 {baseline:.1f} 的 {this_week / baseline:.0%}",
                evidence={"student": stu["nickname"], "this_week": this_week,
                          "baseline_weekly": round(baseline, 2), "ratio": ratio},
                created_at=self.now,
                suggested_action="按 KSTAR ΔE 的信号，先问「最近卡在哪」而不是催进度",
            ))
        return alerts

    # -- entry point -----------------------------------------------------
    def run(
        self,
        messages: Sequence[Message],
        submissions: Sequence[Submission],
        claims: Sequence[Claim] = (),
    ) -> list[Alert]:
        alerts: list[Alert] = []
        alerts += self._deadline_alerts(submissions)
        alerts += self._low_completion_alerts(submissions)
        alerts += self._silent_alerts(messages)
        alerts += self._claim_alerts(claims, submissions)
        alerts += self._activity_drop_alerts(messages)
        alerts.sort(key=lambda a: (SEVERITY_ORDER.get(a.severity, 9), a.type, a.subject))
        log.info("alerts: %d total (%s)", len(alerts), _summary(alerts))
        return alerts

    # -- rendering -------------------------------------------------------
    @staticmethod
    def to_markdown(alerts: Sequence[Alert], now: datetime | None = None) -> str:
        if not alerts:
            return "# 预警\n\n当前没有触发任何预警。\n"
        lines = [f"# 班级预警（{fmt_ts(now or alerts[0].created_at)}）", ""]
        by_type: dict[str, list[Alert]] = {}
        for alert in alerts:
            by_type.setdefault(alert.type, []).append(alert)
        for alert_type, items in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
            lines.append(f"## {alert_type}（{len(items)}）")
            lines.append("")
            lines.append("| 等级 | 对象 | 说明 | 建议 |")
            lines.append("|---|---|---|---|")
            for alert in items[:20]:
                lines.append(f"| {alert.severity} | {alert.subject} | {alert.message} | {alert.suggested_action} |")
            if len(items) > 20:
                lines.append(f"| … | | 共 {len(items)} 条 | |")
            lines.append("")
        return "\n".join(lines)


def _summary(alerts: Sequence[Alert]) -> str:
    counts: dict[str, int] = {}
    for alert in alerts:
        counts[alert.type] = counts.get(alert.type, 0) + 1
    return ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none"
