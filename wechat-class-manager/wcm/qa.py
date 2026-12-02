"""Layer 2d — Q&A extractor: turn a message stream into a searchable course FAQ.

WeChat threads are shallow: students reply with ``reply_to`` only about half the
time, so pairing cannot rely on message metadata alone.  The extractor therefore
scores every plausible (question, answer) pair on three independent signals:

* **reply link** — the answer quotes the question (strongest, 0.40)
* **time proximity** — minutes since the question, decayed (0.25)
* **content fit** — an answer-ish message that is not itself a question (0.35)

Pairs below ``MIN_SCORE`` are dropped rather than guessed: a wrong FAQ entry is
worse than a missing one, because teachers will quote it back to students.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from .config import Config
from .schema import Message, QAPair
from .util import get_logger, truncate

log = get_logger("wcm.qa")

MIN_SCORE = 0.45

# Stopwords that carry no topical signal but appear in almost every chat message.
_STOP_BIGRAMS = {
    "可以", "这个", "那个", "就是", "什么", "怎么", "我们", "你们", "他们", "还是",
    "不是", "没有", "现在", "然后", "所以", "因为", "但是", "已经", "一下", "应该",
    "时候", "一个", "没有", "知道", "觉得", "感觉", "比较", "有点", "真的",
}


def _tokens(text: str) -> set[str]:
    """Cheap topical tokens: latin words + CJK bigrams, minus chat stopwords."""
    latin = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}", text)}
    cjk = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    bigrams: set[str] = set()
    for run in cjk:
        for i in range(len(run) - 1):
            pair = run[i : i + 2]
            if pair not in _STOP_BIGRAMS:
                bigrams.add(pair)
    return latin | bigrams


def topical_overlap(question: str, answer: str) -> float:
    """Fraction of the question's topical tokens that the answer echoes."""
    q_tokens = _tokens(question)
    if not q_tokens:
        return 1.0
    a_tokens = _tokens(answer)
    if not a_tokens:
        return 0.0
    return len(q_tokens & a_tokens) / len(q_tokens)

TOPIC_LEXICON = [
    "GitHub", "SKILL.md", "README", "AAR", "proposal", "demo", "部署", "命名",
    "论文", "翻译", "术语表", "评审", "仓库", "前端", "域名", "公众号", "阅读量",
    "加油站", "截止", "提交", "模板", "分类", "图谱", "知识库", "提示词", "模型",
]


@dataclass
class _Candidate:
    msg: Message
    score: float
    reasons: list[str]


class QAExtractor:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or Config()
        self.window_minutes = int(self.cfg.routing.get("question_answer_window_hours", 72) * 60)

    def _candidates(self, question: Message, following: Sequence[Message]) -> list[_Candidate]:
        out: list[_Candidate] = []
        for msg in following:
            gap = (msg.timestamp - question.timestamp).total_seconds() / 60
            if gap < 0 or gap > self.window_minutes:
                continue
            if msg.sender.wechat_id == question.sender.wechat_id:
                continue
            if msg.type in ("system",):
                continue
            if msg.intent == "question" or ("?" in msg.text or "？" in msg.text):
                continue
            if msg.intent not in ("answer", "resource", "discussion"):
                continue

            score, reasons = 0.0, []
            if msg.reply_to and msg.reply_to == question.msg_id:
                score += 0.40
                reasons.append("threaded-reply")
            elif msg.intent == "answer":
                score += 0.20
                reasons.append("answer-like")
            proximity = max(0.0, 1 - gap / self.window_minutes)
            score += 0.25 * proximity
            reasons.append(f"gap={gap:.0f}m")
            length = len(msg.content)
            if length >= 12:
                score += 0.20
            if length >= 40:
                score += 0.10
            if re.search(r"https?://|`|```|^\s*\d+\.", msg.content):
                score += 0.05
            if msg.is_from_teacher:
                score += 0.05
            # A reply that shares no vocabulary with the question is usually a
            # different conversation that happened to land nearby.
            overlap = topical_overlap(question.content, msg.content)
            if overlap < 0.10:
                score -= 0.20
                reasons.append(f"low-overlap={overlap:.2f}")
            out.append(_Candidate(msg, max(0.0, min(1.0, score)), reasons))

        out.sort(key=lambda c: (-c.score, c.msg.timestamp))
        return out

    def _topic_tags(self, question: str, answer: str, challenge: str | None) -> list[str]:
        blob = f"{question} {answer}"
        tags = [tag for tag in TOPIC_LEXICON if tag in blob]
        if challenge:
            ch = self.cfg.challenges["by_id"].get(challenge, {})
            name = ch.get("name_cn")
            if name and name not in tags:
                tags.insert(0, name)
        if not tags:
            tags = [challenge] if challenge else ["general"]
        return tags[:4]

    def _quality(self, candidate: _Candidate, question: Message) -> float:
        answer = candidate.msg
        latency = max(0.0, 1 - (answer.timestamp - question.timestamp).total_seconds() / 60 / self.window_minutes)
        length = min(1.0, len(answer.content) / 80)
        richness = 0.15 if re.search(r"https?://|`|```", answer.content) else 0.0
        threaded = 0.15 if answer.reply_to == question.msg_id else 0.0
        score = 0.35 * candidate.score + 0.25 * latency + 0.25 * length + richness + threaded
        return round(min(1.0, score), 3)

    def extract(self, messages: Sequence[Message]) -> list[QAPair]:
        ordered = sorted(messages, key=lambda m: m.timestamp)
        by_id = {m.msg_id: m for m in ordered}
        # index by position so "following" is a slice, not a filter
        pairs: list[QAPair] = []
        taken_answers: set[str] = set()
        for idx, question in enumerate(ordered):
            if question.intent != "question":
                continue
            following = ordered[idx + 1 : idx + 1 + 200]
            candidates = [c for c in self._candidates(question, following) if c.msg.msg_id not in taken_answers]
            if not candidates:
                continue
            best = candidates[0]
            if best.score < MIN_SCORE:
                continue
            answer = by_id[best.msg.msg_id]
            taken_answers.add(answer.msg_id)
            pairs.append(
                QAPair(
                    qa_id=f"qa_{len(pairs) + 1:04d}",
                    question_msg_id=question.msg_id,
                    question=question.content,
                    asker_id=question.sender.wechat_id,
                    asker_name=question.sender.nickname,
                    asked_at=question.timestamp,
                    answer_msg_id=answer.msg_id,
                    answer=answer.content,
                    answerer_id=answer.sender.wechat_id,
                    answerer_name=answer.sender.nickname,
                    answered_at=answer.timestamp,
                    topic_tags=self._topic_tags(question.content, answer.content, question.challenge_ref),
                    quality_score=self._quality(best, question),
                    challenge_ref=question.challenge_ref,
                )
            )
        pairs.sort(key=lambda p: -p.quality_score)
        log.info("extracted %d Q&A pairs (of %d questions)",
                 len(pairs), sum(1 for m in ordered if m.intent == "question"))
        return pairs

    # -- FAQ view --------------------------------------------------------
    def faq(self, pairs: Sequence[QAPair], topic: str | None = None, limit: int = 5) -> list[QAPair]:
        """Rank pairs for a topic query; empty topic returns the highest-quality ones."""
        selected = list(pairs)
        if topic:
            needle = topic.lower()
            scored = []
            for pair in selected:
                haystack = f"{pair.question} {pair.answer} {' '.join(pair.topic_tags)}".lower()
                overlap = haystack.count(needle)
                if overlap:
                    scored.append((overlap * 0.3 + pair.quality_score, pair))
            scored.sort(key=lambda item: -item[0])
            return [pair for _, pair in scored[:limit]]
        return sorted(selected, key=lambda p: -p.quality_score)[:limit]

    def stats(self, pairs: Sequence[QAPair]) -> dict:
        if not pairs:
            return {"count": 0}
        avg_quality = sum(p.quality_score for p in pairs) / len(pairs)
        answered_by: dict[str, int] = {}
        for pair in pairs:
            answered_by[pair.answerer_name] = answered_by.get(pair.answerer_name, 0) + 1
        topics: dict[str, int] = {}
        for pair in pairs:
            for tag in pair.topic_tags:
                topics[tag] = topics.get(tag, 0) + 1
        fast = sum(1 for p in pairs
                   if (p.answered_at - p.asked_at).total_seconds() <= 3600)
        return {
            "count": len(pairs),
            "avg_quality": round(avg_quality, 3),
            "answered_within_1h": fast,
            "top_answerers": dict(sorted(answered_by.items(), key=lambda kv: -kv[1])[:5]),
            "top_topics": dict(sorted(topics.items(), key=lambda kv: -kv[1])[:8]),
        }
