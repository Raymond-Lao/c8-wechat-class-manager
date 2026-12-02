"""Layer 3b — natural-language query router.

The teacher's interface is a sentence, not SQL:

    「张三提交了哪些挑战？」  「C4 还有谁没交？」  「最近一周谁最活跃？」
    「关于 GitHub 的常见问题有哪些？」  「各挑战完成率」

``QueryEngine`` maps a sentence onto one of eight intents with slot extraction
(student / challenge / time window), executes it against the property graph, and
returns both a rendered Chinese answer and the structured payload (so a UI, a test,
or an agent can consume the same result).

Design choice: intent routing is regex + lexicon, not an LLM.  The set of questions a
teacher asks is small and stable, sub-100 ms answers matter more than open-ended
flexibility, and — importantly — a rule-based router can say "I don't know how to
answer that" instead of hallucinating a class statistic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Sequence

from .config import Config, normalize_challenge_id
from .graph import GraphStore, node_id
from .schema import INTENT_ZH, Message, QAPair, Submission
from .util import CST, fmt_ts, get_logger, parse_ts, truncate

log = get_logger("wcm.query")

INTENT_LABELS = {
    "missing": "谁没交 / 缺交清单",
    "student_submissions": "某个学生提交了哪些挑战",
    "active": "活跃度排行",
    "faq": "常见问题（Q&A 沉淀）",
    "completion": "各挑战完成率",
    "profile": "学生画像",
    "risk": "风险预警",
    "status": "班级整体状态",
    "help": "无法识别",
}

HELP_TEXT = (
    "支持的问题类型：\n"
    "1. 谁没交 —— 「C4 还有谁没交？」\n"
    "2. 学生提交 —— 「张雨桐提交了哪些挑战？」\n"
    "3. 活跃度 —— 「最近一周谁最活跃？」\n"
    "4. 常见问题 —— 「关于 GitHub 的常见问题有哪些？」\n"
    "5. 完成率 —— 「各挑战完成率是多少？」\n"
    "6. 学生画像 —— 「李瑞翔的画像」\n"
    "7. 风险 —— 「现在谁需要重点关注？」\n"
    "8. 班级状态 —— 「这周班级状态如何？」"
)


@dataclass
class Answer:
    intent: str
    question: str
    text: str
    data: dict = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "intent": self.intent,
            "intent_label": INTENT_LABELS.get(self.intent, self.intent),
            "question": self.question,
            "answer": self.text,
            "data": self.data,
            "evidence": self.evidence,
        }


class QueryEngine:
    def __init__(
        self,
        cfg: Config,
        store: GraphStore,
        messages: Sequence[Message],
        submissions: Sequence[Submission],
        qa_pairs: Sequence[QAPair],
        now: datetime | None = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.messages = sorted(messages, key=lambda m: m.timestamp)
        self.submissions = list(submissions)
        self.qa_pairs = list(qa_pairs)
        self.now = now or (self.messages[-1].timestamp if self.messages else datetime.now(tz=CST))
        self.students = {s["nickname"]: s for s in cfg.students}

    # -- routing ---------------------------------------------------------
    def _extract_challenge(self, question: str) -> str | None:
        m = re.search(r"[Cc]\s?([1-8])", question)
        if m:
            cid = normalize_challenge_id(f"C{m.group(1)}", self.cfg.challenge_ids)
            return cid if cid in self.cfg.challenge_ids else None
        for cid in self.cfg.challenge_ids:
            ch = self.cfg.challenges["by_id"][cid]
            if ch["name_cn"] in question or ch["name_en"].lower() in question.lower():
                return cid
        return None

    def _extract_student(self, question: str) -> dict | None:
        for nickname, stu in self.students.items():
            if nickname in question:
                return stu
        return None

    def _extract_window(self, question: str) -> int:
        m = re.search(r"(?:最近|近|过去)\s*(\d+)\s*天", question)
        if m:
            return int(m.group(1))
        if "两周" in question:
            return 14
        if "这周" in question or "本周" in question or "一周" in question:
            return 7
        if "今天" in question:
            return 1
        if "这个月" in question or "本月" in question:
            return 30
        return 7

    def _extract_topic(self, question: str) -> str | None:
        """Pull the FAQ topic out of「关于 X 的常见问题」/「X 的问题有哪些」."""
        m = re.search(r"关于(.{1,12}?)(?:的)?(?:常见)?问题", question)
        if m:
            return m.group(1).strip()
        m = re.search(r"(.{1,12}?)(?:相关)?的?(?:常见)?问题(?:有|是)", question)
        if m:
            return m.group(1).strip()
        return None

    def _route(self, question: str) -> str:
        q = question.strip()
        lowered = q.lower()
        if re.search(r"(没交|未交|缺交|没提交|未提交|missing|欠交)", q):
            return "missing"
        if re.search(r"(最活跃|活跃度|发言最多|谁最活跃|活跃排行)", q):
            return "active"
        if re.search(r"(常见问题|faq|问答|问题有哪些|问题有哪些|关于.+问题)", lowered) or "faq" in lowered:
            return "faq"
        if re.search(r"(完成率|完成情况|提交率|覆盖率|进度|各挑战)", q):
            return "completion"
        if re.search(r"(风险|重点关注|掉队|预警|需要关注|关怀)", q):
            return "risk"
        student = self._extract_student(q)
        if student and re.search(r"(提交|交了什么|交了哪些|提交了哪些)", q):
            return "student_submissions"
        if student:
            return "profile"
        if re.search(r"(状态|怎么样|周报|整体|班级情况|概况)", q):
            return "status"
        return "help"

    # -- helpers ---------------------------------------------------------
    def _student_node(self, stu: dict) -> str:
        return node_id("Student", stu["wechat_id"])

    def _student_messages(self, stu: dict, since: datetime | None = None) -> list[Message]:
        return [
            m for m in self.messages
            if m.sender.wechat_id == stu["wechat_id"] and (since is None or m.timestamp >= since)
        ]

    def _submissions_of(self, stu: dict) -> list[Submission]:
        return [s for s in self.submissions if s.student_id == stu["student_id"]]

    def _activity_scores(self, days: int) -> list[dict]:
        since = self.now - timedelta(days=days)
        rows = []
        for stu in self.cfg.students:
            msgs = self._student_messages(stu, since)
            substantive = [m for m in msgs if m.intent in ("question", "answer", "discussion", "submission", "resource")]
            answered = sum(1 for p in self.qa_pairs if p.answerer_id == stu["wechat_id"] and p.answered_at >= since)
            scores = {
                "student_id": stu["student_id"],
                "student_name": stu["nickname"],
                "messages": len(msgs),
                "substantive": len(substantive),
                "answers_given": answered,
                "score": round(len(substantive) + 2 * answered, 2),
            }
            rows.append(scores)
        rows.sort(key=lambda r: (-r["score"], -r["messages"]))
        return rows

    def _completion_rows(self) -> list[dict]:
        total = len(self.cfg.students)
        rows = []
        for cid in self.cfg.challenge_ids:
            ch = self.cfg.challenges["by_id"][cid]
            subs = [s for s in self.submissions if s.challenge_id == cid]
            complete = [s for s in subs if s.complete]
            due = ch.get("due_date")
            started = True
            if due:
                started = parse_ts(f"{due}T23:59:59+08:00") <= self.now
            rows.append({
                "challenge_id": cid,
                "name": ch["name_cn"],
                "due_date": due,
                "started": started,
                "submitted": len({s.student_id for s in subs}),
                "complete": len(complete),
                "incomplete": len({s.student_id for s in subs}) - len(complete),
                "missing": total - len({s.student_id for s in subs}),
                "coverage": round(len(complete) / total, 3) if total else 0.0,
            })
        return rows

    # -- handlers --------------------------------------------------------
    def _answer_missing(self, question: str) -> Answer:
        cid = self._extract_challenge(question)
        targets = [cid] if cid else self.cfg.challenge_ids
        rows: list[dict] = []
        for target in targets:
            total = len(self.cfg.students)
            subs = [s for s in self.submissions if s.challenge_id == target]
            done_ids = {s.student_id for s in subs if s.complete}
            incomplete = {}
            for sub in subs:
                if not sub.complete:
                    incomplete.setdefault(sub.student_id, set()).update(sub.missing_kinds)
            for stu in self.cfg.students:
                if stu["student_id"] in done_ids:
                    continue
                if stu["student_id"] in incomplete:
                    rows.append({"challenge": target, "student": stu["nickname"],
                                 "state": "文件不齐", "detail": "缺 " + "、".join(sorted(incomplete[stu["student_id"]]))})
                else:
                    rows.append({"challenge": target, "student": stu["nickname"],
                                 "state": "未提交", "detail": "—"})
        if not rows:
            text = f"{targets[0] if cid else '所有挑战'} 全部提交完毕，没有缺交。" if cid else "所有挑战都已完成提交。"
        else:
            header = f"**{cid}（{self.cfg.challenges['by_id'][cid]['name_cn']}）**" if cid else "**全部挑战**"
            lines = [f"{header} 未完成提交 {len(rows)} 条：", "", "| 学生 | 状态 | 说明 |", "|---|---|---|"]
            for row in rows[:40]:
                lines.append(f"| {row['student']} | {row['state']} | {row['detail']} |")
            if len(rows) > 40:
                lines.append(f"| … | 共 {len(rows)} 条 | |")
            text = "\n".join(lines)
        return Answer("missing", question, text,
                      {"challenge": cid, "rows": rows},
                      ["graph: Student -[SUBMITTED]-> Submission -[OF_CHALLENGE]-> Challenge",
                       "completeness = required_kinds − present_kinds"])

    def _answer_student_submissions(self, question: str, stu: dict) -> Answer:
        subs = self._submissions_of(stu)
        if not subs:
            text = f"{stu['nickname']} 目前没有任何提交记录。"
        else:
            lines = [f"**{stu['nickname']}** 共 {len(subs)} 次提交：", "",
                     "| 挑战 | 时间 | 状态 | 文件 |", "|---|---|---|---|"]
            for sub in sorted(subs, key=lambda s: s.timestamp):
                state = "完整" if sub.complete else "缺 " + "、".join(sub.missing_kinds)
                files = "、".join(f.name for f in sub.files)
                lines.append(f"| {sub.challenge_id} | {sub.timestamp:%m-%d %H:%M} | {state} | {truncate(files, 36)} |")
            text = "\n".join(lines)
        return Answer("student_submissions", question, text,
                      {"student": stu["nickname"], "submissions": [s.to_dict() for s in subs]},
                      [f"graph: {self._student_node(stu)} -[SUBMITTED]-> *"])

    def _answer_active(self, question: str) -> Answer:
        days = self._extract_window(question)
        rows = self._activity_scores(days)[:5]
        lines = [f"最近 {days} 天活跃度 Top {len(rows)}（有效发言 + 2×答疑数）：", "",
                 "| # | 学生 | 发言 | 有效发言 | 答疑 | 得分 |", "|---|---|---|---|---|---|"]
        for idx, row in enumerate(rows, 1):
            lines.append(f"| {idx} | {row['student_name']} | {row['messages']} | {row['substantive']} | {row['answers_given']} | {row['score']:.0f} |")
        return Answer("active", question, "\n".join(lines),
                      {"days": days, "ranking": rows},
                      ["graph: Student -[SENT]-> Message", f"window = now-{days}d"])

    def _answer_completion(self, question: str) -> Answer:
        rows = self._completion_rows()
        lines = ["各挑战完成率：", "", "| 挑战 | 名称 | 截止 | 完整提交 | 文件不齐 | 未提交 | 覆盖率 |",
                 "|---|---|---|---|---|---|---|"]
        for row in rows:
            mark = "" if row["started"] else " ⏳"
            lines.append(f"| {row['challenge_id']} | {row['name']} | {row['due_date']} | {row['complete']} | {row['incomplete']} | {row['missing']} | {row['coverage']:.0%}{mark} |")
        started = [r for r in rows if r["started"]]
        complete_sum = sum(r["complete"] for r in rows)
        possible = len(rows) * len(self.cfg.students)
        started_avg = sum(r["coverage"] for r in started) / len(started) if started else 0.0
        lines += ["", f"已开始挑战平均覆盖率 **{started_avg:.0%}**；全学期累计 "
                      f"{complete_sum}/{possible} = **{complete_sum / possible:.0%}**"
                      f"（按 {len(self.cfg.students)} 人 × {len(rows)} 挑战计）"]
        return Answer("completion", question, "\n".join(lines), {"rows": rows},
                      ["graph: OF_CHALLENGE + completeness flag"])

    def _answer_faq(self, question: str) -> Answer:
        topic = self._extract_topic(question)
        cid = self._extract_challenge(question)
        pool = list(self.qa_pairs)
        if cid:
            pool = [p for p in pool if p.challenge_ref == cid] or pool
        from .qa import QAExtractor
        selected = QAExtractor(self.cfg).faq(pool, topic, limit=5)
        if not selected:
            text = "暂时没有匹配的问答对。"
        else:
            lines = [f"找到 {len(selected)} 条相关问答" + (f"（主题：{topic}）" if topic else "") + "：", ""]
            for idx, pair in enumerate(selected, 1):
                lines.append(f"**Q{idx}. {pair.question}**")
                lines.append(f"A（{pair.answerer_name}）：{truncate(pair.answer, 120)}")
                lines.append(f"  质量分 {pair.quality_score:.2f} ｜ 标签 {('/'.join(pair.topic_tags))}")
                lines.append("")
            text = "\n".join(lines).rstrip()
        return Answer("faq", question, text,
                      {"topic": topic, "pairs": [p.to_dict() for p in selected]},
                      ["graph: (Student)-[ASKED]->(QAPair)<-[ANSWERED]-(Student)"])

    def _answer_profile(self, question: str, stu: dict) -> Answer:
        msgs = self._student_messages(stu)
        since = self.now - timedelta(days=30)
        recent = [m for m in msgs if m.timestamp >= since]
        by_intent: dict[str, int] = {}
        for msg in msgs:
            by_intent[msg.intent or "unknown"] = by_intent.get(msg.intent or "unknown", 0) + 1
        subs = self._submissions_of(stu)
        complete = [s for s in subs if s.complete]
        asked = [p for p in self.qa_pairs if p.asker_id == stu["wechat_id"]]
        answered = [p for p in self.qa_pairs if p.answerer_id == stu["wechat_id"]]
        last = msgs[-1].timestamp if msgs else None
        silent_days = (self.now - last).days if last else 999
        mentors = [n.key for n in self.store.neighbors(self._student_node(stu), "MENTORED", "out")]
        mentors_of = [n.key for n in self.store.neighbors(self._student_node(stu), "MENTORED", "in")]

        lines = [f"**{stu['nickname']}**（{stu.get('major', '')}）画像", ""]
        started = [r for r in self._completion_rows() if r["started"]]
        lines.append(f"- 提交：{len(complete)} 个挑战完整提交（已开始 {len(started)} 个，共 {len(self.cfg.challenge_ids)} 个；提交记录 {len(subs)} 次）")
        lines.append(f"- 发言：累计 {len(msgs)} 条，近 30 天 {len(recent)} 条")
        lines.append(f"- 提问/答疑：提问 {len(asked)} 次，回答他人 {len(answered)} 次")
        lines.append(f"- 最近发言：{fmt_ts(last) if last else '从未发言'}" + (f"（{silent_days} 天前）" if last else ""))
        if by_intent:
            top = sorted(by_intent.items(), key=lambda kv: -kv[1])[:4]
            lines.append("- 发言结构：" + "、".join(f"{INTENT_ZH.get(k, k)} {v}" for k, v in top))
        if answered:
            avg = sum(p.quality_score for p in answered) / len(answered)
            lines.append(f"- 答疑质量：均分 {avg:.2f}")
        if mentors:
            lines.append(f"- 帮助过：{len(set(mentors))} 位同学（MENTORED 出边）")
        if mentors_of:
            lines.append(f"- 受过帮助：{len(set(mentors_of))} 位同学")
        return Answer("profile", question, "\n".join(lines), {
            "student": stu["nickname"], "submissions": len(subs), "complete": len(complete),
            "messages": len(msgs), "asked": len(asked), "answered": len(answered),
            "by_intent": by_intent, "silent_days": silent_days,
        }, [f"graph: {self._student_node(stu)} neighbors"])

    def _answer_risk(self, question: str) -> Answer:
        silent_days = int(self.cfg.routing.get("silent_days", 7))
        risk_rows: list[dict] = []
        for stu in self.cfg.students:
            msgs = self._student_messages(stu)
            last = msgs[-1].timestamp if msgs else None
            silent = (self.now - last).days if last else 999
            missing: list[str] = []
            incomplete: list[str] = []
            for cid in self.cfg.challenge_ids:
                ch = self.cfg.challenges["by_id"][cid]
                due = ch.get("due_date")
                if not due:
                    continue
                due_dt = parse_ts(f"{due}T23:59:59+08:00")
                if due_dt >= self.now:
                    # Not yet due: that's the deadline_soon alert's job, not a risk verdict.
                    continue
                subs = [s for s in self.submissions if s.student_id == stu["student_id"] and s.challenge_id == cid]
                if not subs:
                    missing.append(cid)
                elif not any(s.complete for s in subs):
                    incomplete.append(cid)
            reasons = []
            if missing:
                reasons.append("逾期未交 " + "、".join(missing))
            if incomplete:
                reasons.append("文件不齐 " + "、".join(incomplete))
            if last is None:
                reasons.append("从未在群里发言")
            elif silent >= silent_days:
                reasons.append(f"已 {silent} 天未发言")
            if reasons:
                severity = "high" if (len(missing) >= 2 or (last is None) or silent >= silent_days * 2) else "medium"
                risk_rows.append({"student": stu["nickname"], "student_id": stu["student_id"],
                                  "reasons": reasons, "severity": severity,
                                  "silent_days": silent if last else None})
        risk_rows.sort(key=lambda r: (r["severity"] != "high", -len(r["reasons"])))
        if not risk_rows:
            text = "当前没有触发风险规则的学生。"
        else:
            high = sum(1 for r in risk_rows if r["severity"] == "high")
            lines = [f"需要关注的学生 {len(risk_rows)} 人（high {high} / medium {len(risk_rows) - high}）：", "",
                     "| 学生 | 等级 | 原因 |", "|---|---|---|"]
            for row in risk_rows[:12]:
                lines.append(f"| {row['student']} | {row['severity']} | {'；'.join(row['reasons'])} |")
            if len(risk_rows) > 12:
                lines.append(f"| … | | 共 {len(risk_rows)} 人 |")
            text = "\n".join(lines)
        return Answer("risk", question, text, {"rows": risk_rows},
                      ["rules: overdue missing/incomplete + silence window"])

    def _answer_status(self, question: str) -> Answer:
        days = self._extract_window(question)
        since = self.now - timedelta(days=days)
        recent = [m for m in self.messages if m.timestamp >= since]
        active = {m.sender.wechat_id for m in recent}
        subs_recent = [s for s in self.submissions if s.timestamp >= since]
        qa_recent = [p for p in self.qa_pairs if p.asked_at >= since]
        completion = self._completion_rows()
        started_rows = [r for r in completion if r["started"]] or completion
        avg_cov = sum(r["coverage"] for r in started_rows) / len(started_rows) if started_rows else 0
        by_intent: dict[str, int] = {}
        for msg in recent:
            by_intent[msg.intent or "unknown"] = by_intent.get(msg.intent or "unknown", 0) + 1
        lines = [f"**最近 {days} 天班级状态**（截至 {self.now:%m-%d %H:%M}）", ""]
        lines.append(f"- 消息 {len(recent)} 条，活跃 {len(active)}/{len(self.cfg.students)} 人")
        lines.append(f"- 新增提交 {len(subs_recent)} 次（完整 {sum(1 for s in subs_recent if s.complete)}）")
        lines.append(f"- 新增问答 {len(qa_recent)} 对")
        lines.append(f"- 已开始挑战平均覆盖率 {avg_cov:.0%}")
        if by_intent:
            top = sorted(by_intent.items(), key=lambda kv: -kv[1])[:3]
            lines.append("- 消息结构：" + "、".join(f"{INTENT_ZH.get(k, k)} {v}" for k, v in top))
        # one actionable recommendation, not a dashboard dump
        lowest = min(started_rows, key=lambda r: r["coverage"]) if started_rows else None
        risk = self._answer_risk("谁需要关注").data["rows"]
        if lowest and lowest["coverage"] < 0.5:
            lines += ["", f"👉 建议优先催 {lowest['challenge_id']}（覆盖率 {lowest['coverage']:.0%}）。"]
        if risk:
            lines.append(f"👉 {len(risk)} 位同学触发风险规则，可用「谁需要关注」查看明细。")
        return Answer("status", question, "\n".join(lines), {
            "days": days, "messages": len(recent), "active_students": len(active),
            "submissions": len(subs_recent), "qa": len(qa_recent),
            "avg_coverage": round(avg_cov, 3), "by_intent": by_intent,
        }, ["graph: aggregate over Message/Submission/QAPair"])

    # -- entry point -----------------------------------------------------
    def ask(self, question: str) -> Answer:
        intent = self._route(question)
        log.debug("query %r -> %s", truncate(question, 40), intent)
        if intent == "missing":
            return self._answer_missing(question)
        if intent == "active":
            return self._answer_active(question)
        if intent == "faq":
            return self._answer_faq(question)
        if intent == "completion":
            return self._answer_completion(question)
        if intent == "risk":
            return self._answer_risk(question)
        stu = self._extract_student(question)
        if intent == "student_submissions" and stu:
            return self._answer_student_submissions(question, stu)
        if intent == "profile" and stu:
            return self._answer_profile(question, stu)
        if intent == "status":
            return self._answer_status(question)
        return Answer("help", question, HELP_TEXT, {"supported": list(INTENT_LABELS)}, ["no route matched"])

    # -- demo ------------------------------------------------------------
    DEMO_QUESTIONS = [
        "C4 还有谁没交？",
        "张雨桐提交了哪些挑战？",
        "最近一周谁最活跃？",
        "关于 GitHub 的常见问题有哪些？",
        "各挑战完成率是多少？",
        "李瑞翔的画像",
        "现在谁需要重点关注？",
        "这周班级状态如何？",
    ]

    def demo(self) -> list[Answer]:
        return [self.ask(q) for q in self.DEMO_QUESTIONS]
