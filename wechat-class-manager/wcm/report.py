"""Layer 4b — report engine: a weekly brief that a teacher can paste into the group.

The output is deliberately *one page*: KPIs, per-challenge completion, the top five
contributors, the three best Q&A pairs, and the alerts worth acting on.  It is
Markdown so it can be pasted into WeChat, converted to a 公众号 article (C7), or
rendered by the dashboard — one source, three outlets.

Every number is computed from the same objects the dashboard and the queries use, so
the report cannot drift from the live system.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence

from .config import Config
from .schema import Alert, Message, QAPair, Submission
from .util import CST, ensure_dir, fmt_ts, get_logger, parse_ts

log = get_logger("wcm.report")

INTENT_ZH = {
    "submission": "提交", "question": "提问", "answer": "回答", "discussion": "讨论",
    "announcement": "通知", "resource": "资源", "social": "闲聊", "system": "系统",
}


@dataclass
class Report:
    title: str
    markdown: str
    snapshot: dict
    path: str | None = None


class ReportEngine:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or Config()

    # -- stats -----------------------------------------------------------
    def _term_week(self, now: datetime, first: datetime | None) -> int:
        start = first or now - timedelta(days=7)
        return max(1, int(((now - start).days) // 7) + 1)

    def _completion_rows(self, submissions: Sequence[Submission], now: datetime | None = None) -> list[dict]:
        total = len(self.cfg.students) or 1
        rows = []
        for cid in self.cfg.challenge_ids:
            ch = self.cfg.challenges["by_id"][cid]
            subs = [s for s in submissions if s.challenge_id == cid]
            complete = {s.student_id for s in subs if s.complete}
            due = ch.get("due_date")
            started = True
            if now is not None and due:
                started = parse_ts(f"{due}T23:59:59+08:00") <= now
            rows.append({
                "challenge": cid,
                "name": ch["name_cn"],
                "due": due,
                "started": started,
                "submitted": len({s.student_id for s in subs}),
                "complete": len(complete),
                "incomplete": len({s.student_id for s in subs}) - len(complete),
                "coverage": round(len(complete) / total, 3),
            })
        return rows

    def _top_active(self, messages: Sequence[Message], since: datetime, qa_pairs: Sequence[QAPair]) -> list[dict]:
        student_ids = {s["wechat_id"] for s in self.cfg.students}
        scores: dict[str, dict] = {}
        for msg in messages:
            if msg.timestamp < since or msg.type == "system" or msg.sender.wechat_id not in student_ids:
                continue
            entry = scores.setdefault(msg.sender.wechat_id, {
                "name": msg.sender.nickname, "messages": 0, "substantive": 0, "answers": 0})
            entry["messages"] += 1
            if msg.intent in ("question", "answer", "discussion", "submission", "resource"):
                entry["substantive"] += 1
        for pair in qa_pairs:
            if pair.answered_at < since or pair.answerer_id not in student_ids:
                continue
            entry = scores.setdefault(pair.answerer_id, {
                "name": pair.answerer_name, "messages": 0, "substantive": 0, "answers": 0})
            entry["answers"] += 1
        rows = list(scores.values())
        for row in rows:
            row["score"] = row["substantive"] + 2 * row["answers"]
        rows.sort(key=lambda r: (-r["score"], -r["messages"]))
        return rows[:5]

    def _best_qa(self, qa_pairs: Sequence[QAPair], since: datetime, limit: int = 3) -> list[QAPair]:
        recent = [p for p in qa_pairs if p.asked_at >= since]
        pool = recent or list(qa_pairs)
        return sorted(pool, key=lambda p: -p.quality_score)[:limit]

    def _alert_summary(self, alerts: Sequence[Alert]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for alert in alerts:
            counts[alert.type] = counts.get(alert.type, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    # -- build -----------------------------------------------------------
    def build(
        self,
        messages: Sequence[Message],
        submissions: Sequence[Submission],
        qa_pairs: Sequence[QAPair],
        alerts: Sequence[Alert] = (),
        now: datetime | None = None,
        days: int = 7,
        label: str | None = None,
    ) -> Report:
        now = now or (max((m.timestamp for m in messages), default=datetime.now(tz=CST)))
        since = now - timedelta(days=days)
        window_msgs = [m for m in messages if since <= m.timestamp <= now]
        first = min((m.timestamp for m in messages), default=None)
        week = self._term_week(now, first)
        title = label or f"Elite20 班级周报 · 第 {week} 周"

        by_intent: dict[str, int] = {}
        for msg in window_msgs:
            by_intent[msg.intent or "unknown"] = by_intent.get(msg.intent or "unknown", 0) + 1
        active_students = {m.sender.wechat_id for m in window_msgs} & {s["wechat_id"] for s in self.cfg.students}
        window_subs = [s for s in submissions if since <= s.timestamp <= now]
        window_qa = [p for p in qa_pairs if since <= p.asked_at <= now]
        completion = self._completion_rows(submissions, now=now)
        started = [row for row in completion if row["started"]]
        overall = (sum(r["complete"] for r in completion) /
                   (len(completion) * len(self.cfg.students))) if completion and self.cfg.students else 0.0
        avg_coverage = (sum(r["coverage"] for r in started) / len(started)) if started else 0.0

        lines = [
            f"# {title}",
            "",
            f"> 统计区间：{since:%Y-%m-%d %H:%M} — {now:%Y-%m-%d %H:%M}（{days} 天）｜ 自动生成，数据源：微信群消息流",
            "",
            "## 一、本周概览",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 群消息 | {len(window_msgs)} 条 |",
            f"| 活跃学生 | {len(active_students)} / {len(self.cfg.students)} |",
            f"| 新增提交 | {len(window_subs)} 次（完整 {sum(1 for s in window_subs if s.complete)}） |",
            f"| 新增问答 | {len(window_qa)} 对 |",
            f"| 已开始挑战平均覆盖率 | {avg_coverage:.0%}（全学期累计 {overall:.0%}） |",
            "",
            "消息结构：" + ("、".join(f"{INTENT_ZH.get(k, k)} {v}" for k, v in
                                     sorted(by_intent.items(), key=lambda kv: -kv[1])[:5]) or "—"),
            "",
            "## 二、各挑战完成率",
            "",
            "| 挑战 | 名称 | 截止 | 完整 | 不齐 | 覆盖率 |",
            "|---|---|---|---|---|---|",
        ]
        for row in completion:
            if not row["started"]:
                flag = "⏳ 未开始"
            elif row["coverage"] < 0.5:
                flag = "⚠️"
            else:
                flag = ""
            lines.append(
                f"| {row['challenge']} | {row['name']} | {row['due']} | {row['complete']} | {row['incomplete']} | {row['coverage']:.0%} {flag} |"
            )

        lines += ["", "## 三、活跃 Top 5", "", "| # | 学生 | 发言 | 有效发言 | 答疑 | 得分 |", "|---|---|---|---|---|---|"]
        top = self._top_active(messages, since, qa_pairs)
        for idx, row in enumerate(top, 1):
            lines.append(f"| {idx} | {row['name']} | {row['messages']} | {row['substantive']} | {row['answers']} | {row['score']:.0f} |")

        lines += ["", "## 四、本周最佳 Q&A", ""]
        best = self._best_qa(qa_pairs, since)
        if not best:
            lines.append("_本周没有沉淀出问答对。_")
        for idx, pair in enumerate(best, 1):
            lines += [
                f"**Q{idx}. {pair.question}**",
                "",
                f"A（{pair.answerer_name}）：{pair.answer}",
                "",
                f"<sub>质量分 {pair.quality_score:.2f}｜标签 {'/'.join(pair.topic_tags)}｜"
                f"等待 {int((pair.answered_at - pair.asked_at).total_seconds() // 60)} 分钟</sub>",
                "",
            ]

        lines += ["## 五、风险与提醒", ""]
        summary = self._alert_summary(alerts)
        if not summary:
            lines.append("_本周没有触发预警。_")
        else:
            lines += ["| 类型 | 数量 |", "|---|---|"]
            for alert_type, count in summary.items():
                lines.append(f"| {alert_type} | {count} |")
            high = [a for a in alerts if a.severity == "high"][:5]
            if high:
                lines += ["", "最需要处理的 5 条：", ""]
                for alert in high:
                    lines.append(f"- **{alert.subject}**：{alert.message} → {alert.suggested_action}")
        lines += ["", "## 六、下周建议", ""]
        suggestions = self._suggestions(completion, alerts)
        for idx, text in enumerate(suggestions, 1):
            lines.append(f"{idx}. {text}")
        lines.append("")

        markdown = "\n".join(lines)
        snapshot = {
            "title": title,
            "generated_at": fmt_ts(now),
            "window": {"since": fmt_ts(since), "until": fmt_ts(now), "days": days},
            "kpi": {
                "messages": len(window_msgs),
                "active_students": len(active_students),
                "total_students": len(self.cfg.students),
                "submissions": len(window_subs),
                "complete_submissions": sum(1 for s in window_subs if s.complete),
                "qa_pairs": len(window_qa),
                "avg_coverage": round(avg_coverage, 3),
                "overall_completion": round(overall, 3),
            },
            "by_intent": by_intent,
            "completion": completion,
            "top_active": top,
            "best_qa": [p.to_dict() for p in best],
            "alerts": summary,
        }
        return Report(title=title, markdown=markdown, snapshot=snapshot)

    def _suggestions(self, completion: Sequence[dict], alerts: Sequence[Alert]) -> list[str]:
        out: list[str] = []
        started = [row for row in completion if row.get("started", True)]
        if started:
            lowest = min(started, key=lambda r: r["coverage"])
            if lowest["coverage"] < 0.6:
                out.append(f"优先催 {lowest['challenge']}（{lowest['name']}，覆盖率 {lowest['coverage']:.0%}），"
                           "复述一遍命名规范，减少「交了但没被识别」的情况。")
        overdue = [a for a in alerts if a.type in ("overdue", "deadline_soon")]
        if overdue:
            out.append(f"有 {len(overdue)} 条截止相关预警，建议群内统一提醒 + 对高风险同学私信，不要在群里点名。")
        silent = [a for a in alerts if a.type == "silent_student"]
        if silent:
            out.append(f"{len(silent)} 位同学进入沉默状态，先私信问「卡在哪」，再决定是否催交。")
        claims = [a for a in alerts if a.type == "claimed_no_file"]
        if claims:
            out.append(f"{len(claims)} 条「说交了但没附件」的记录，多数是发到了助教邮箱，群里回一句即可澄清。")
        if not out:
            out.append("保持当前节奏，下周把 Q&A 沉淀整理成 FAQ 发群，减少重复提问。")
        return out

    def save(self, report: Report, out_dir: str = "data/out") -> Report:
        from pathlib import Path
        from .util import project_root

        target_dir = Path(out_dir)
        if not target_dir.is_absolute():
            target_dir = project_root() / target_dir
        ensure_dir(target_dir)
        slug = report.snapshot["generated_at"][:10]
        path = target_dir / f"report_{slug}.md"
        path.write_text(report.markdown, encoding="utf-8")
        report.path = str(path)
        log.info("report written: %s", path)
        return report
