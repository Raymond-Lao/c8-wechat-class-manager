"""Layer 2a — message intent classifier (hybrid: rules first, LLM as fallback).

Why rules first?
----------------
A class group is a *high-volume, low-stakes* stream: hundreds of messages a week,
seven coarse intents.  A rule engine is deterministic, runs offline, costs nothing,
and — critically for a teacher — every verdict is explainable ("submission because
the filename matches 姓名_C5_产出.md").  An LLM is better at the genuinely ambiguous
5–10 % (sarcasm, half-finished replies), so it is used only there, and only if a key
is configured.

The public API is intentionally tiny:

    clf = Classifier(cfg)
    msgs = clf.classify_many(msgs)      # mutates intent/confidence/classifier
    report = evaluate(msgs, labels)     # accuracy + macro-F1 + confusion matrix
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from .config import Config
from .llm import LLMBackend
from .schema import INTENTS, Message
from .util import get_logger, read_jsonl, truncate

log = get_logger("wcm.classifier")

# ---------------------------------------------------------------------------
# Lexicons — kept as data so a teacher can tune them without touching logic
# ---------------------------------------------------------------------------
QUESTION_CUES = ("请问", "怎么", "如何", "为什么", "为啥", "能不能", "可以吗", "有没有",
                 "求问", "问一下", "问问", "是否", "多久", "多少", "哪一", "还是")
ANSWER_CUES = ("可以", "是的", "不是", "建议", "我记得", "我理解", "我当时", "不完全是",
               "应该", "同意", "对的", "没错", "一般来说", "按", "选")
ACK_CUES = ("收到", "好的", "已记录", "看到了", "辛苦", "谢谢")
ANNOUNCE_CUES = ("通知", "公告", "提醒", "截止", "接龙", "加油站", "会议室", "改到",
                 "安排", "【", "统一", "务必", "逾期", "开放")
RESOURCE_CUES = ("http://", "https://", "链接", "资料", "模板", "手册", "教程", "文档",
                 "推荐", "参考", "收藏")
DISCUSSION_CUES = ("我觉得", "同意", "其实", "所以", "但是", "不过", "问题", "思路",
                   "方案", "难", "纠结", "权衡", "感觉", "价值")
SOCIAL_CUES = ("哈哈", "笑死", "早安", "早上好", "晚安", "好耶", "加油", "谢谢", "收到",
               "困", "睡了", "吃饭", "奶茶", "打球", "游戏", "猫", "咖啡", "冷", "热",
               "外卖", "图书馆", "充电宝", "救命", "蓝屏", "放寒假", "熬夜", "快乐",
               "好玩", "好快", "不错", "开黑", "拼单", "爽")
SUBMIT_VERBS = ("提交", "交了", "交上", "上传", "发到", "发你", "邮箱", "传了",
                "查收", "都在上面", "完毕")
SYSTEM_CUES = ("撤回", "加入了群聊", "开启", "群公告已更新", "退出了群聊")

SUBMISSION_FILENAME = re.compile(
    r"(?P<name>[^_\\/]{1,12})_C(?P<cid>[0-9]{1,2})(?P<sub>[A-Z]?)_"
    r"(?P<kind>proposal|demo|AI日志|拿来说明|拿来更新|AAR|W[0-9]+_产出|产出|打包)"
)

ANNOUNCE_WEIGHT = 0.80
DEFAULT_LLM_THRESHOLD = 0.55


@dataclass
class Verdict:
    intent: str
    confidence: float
    evidence: list[str] = field(default_factory=list)
    method: str = "rules"


def _has_any(text: str, cues: Iterable[str]) -> list[str]:
    return [cue for cue in cues if cue in text]


def _filename(msg: Message) -> str:
    if not msg.media_ref:
        return ""
    return str(msg.media_ref).replace("\\", "/").rsplit("/", 1)[-1]


def filename_kind(msg: Message) -> tuple[str, str] | None:
    """Return ``(challenge_id, deliverable_kind)`` if the attachment follows the convention."""
    match = SUBMISSION_FILENAME.search(_filename(msg))
    if not match:
        return None
    return f"C{int(match.group('cid'))}", match.group("kind")


class Classifier:
    """Hybrid intent classifier with order-aware context features."""

    def __init__(self, cfg: Config | None = None, use_llm: bool | None = None, llm_threshold: float | None = None) -> None:
        self.cfg = cfg or Config()
        self.routing = self.cfg.routing
        self.question_window = int(self.routing.get("question_answer_window_hours", 72) * 60)
        self.discussion_window = int(self.routing.get("discussion_window_minutes", 30))
        if use_llm is None:
            use_llm = bool(LLMBackend().available())
        self.llm = LLMBackend() if use_llm else None
        self.llm_threshold = float(llm_threshold if llm_threshold is not None else DEFAULT_LLM_THRESHOLD)

    # -- single message --------------------------------------------------
    def score(self, msg: Message, prev_question: Message | None = None) -> dict[str, float]:
        """Score every intent in [0, 1].  Pure function of (msg, context)."""
        text = msg.text.strip()
        lowered = text.lower()
        fname = _filename(msg)
        scores = {intent: 0.0 for intent in INTENTS}
        # Role comes from the roster (bridge.annotate_senders), never from a hardcoded
        # nickname list — otherwise a redacted corpus with pseudonyms loses all roles.
        is_staff = msg.is_from_teacher

        # --- system -----------------------------------------------------
        if msg.type == "system":
            scores["system"] += 0.95
        if _has_any(text, SYSTEM_CUES):
            scores["system"] += 0.35

        # --- submission -------------------------------------------------
        kind = filename_kind(msg)
        if kind:
            scores["submission"] += 0.90
        if _has_any(text, SUBMIT_VERBS) and re.search(r"C[1-8]", text.upper()):
            scores["submission"] += 0.60
        if msg.type == "file" and not kind:
            # an attachment that is not a submission is usually shared material
            scores["resource"] += 0.25

        # --- question ---------------------------------------------------
        if "?" in text or "？" in text:
            scores["question"] += 0.55
        cue_hits = _has_any(text, QUESTION_CUES)
        scores["question"] += min(0.30, 0.12 * len(cue_hits))
        if re.search(r"(吗|呢|嘛)[。！!？?]?$", text):
            scores["question"] += 0.15
        if len(text) <= 15 and ("吗" in text or "?" in text or "？" in text):
            # short + interrogative in a class group is mostly small talk ("有人拼单奶茶吗")
            scores["social"] += 0.30
        if len(text) <= 20 and text.startswith("有人"):
            # "有人知道…吗" is crowd-chatter, not a course question
            scores["social"] += 0.30

        # --- answer -----------------------------------------------------
        if prev_question is not None and msg.sender.wechat_id != prev_question.sender.wechat_id:
            gap = (msg.timestamp - prev_question.timestamp).total_seconds() / 60
            if 0 <= gap <= self.question_window and not ("?" in text or "？" in text):
                scores["answer"] += 0.40
                scores["discussion"] -= 0.25
        # A cue only counts as an answer marker near the start of the sentence;
        # "这个我可以做成一个 skill" is a statement, not a reply.
        cue_positions = [text.find(cue) for cue in ANSWER_CUES if cue in text]
        if cue_positions:
            near_start = any(0 <= pos <= 8 for pos in cue_positions)
            scores["answer"] += 0.35 if near_start else 0.10
        if is_staff and msg.type == "text" and any(text.startswith(cue) for cue in ACK_CUES) and len(text) <= 8:
            scores["answer"] += 0.55

        # --- announcement ----------------------------------------------
        announce_hits = _has_any(text, ANNOUNCE_CUES)
        if is_staff and announce_hits:
            scores["announcement"] += ANNOUNCE_WEIGHT
        if "@所有人" in text:
            scores["announcement"] += 0.55
        if is_staff and msg.type == "text" and msg.content.startswith("【"):
            scores["announcement"] += 0.30

        # --- resource ---------------------------------------------------
        if "http://" in lowered or "https://" in lowered:
            scores["resource"] += 0.55
        if msg.type == "link":
            scores["resource"] += 0.45
        scores["resource"] += min(0.30, 0.10 * len(_has_any(text, RESOURCE_CUES)))
        if "《" in text and "》" in text:
            scores["resource"] += 0.15

        # --- discussion -------------------------------------------------
        if len(text) >= 15:
            scores["discussion"] += 0.35
        scores["discussion"] += min(0.35, 0.10 * len(_has_any(text, DISCUSSION_CUES)))
        if msg.reply_to:
            scores["discussion"] += 0.10

        # --- social -----------------------------------------------------
        if len(text) <= 12:
            scores["social"] += 0.40
        scores["social"] += min(0.40, 0.12 * len(_has_any(text, SOCIAL_CUES)))
        if msg.type in ("image", "voice") and not kind:
            scores["social"] += 0.45

        # A pure-question sentence should not win "discussion" on length alone.
        if scores["question"] >= 0.55:
            scores["discussion"] -= 0.30
        # A message that is clearly answering a live question is not a link dump.
        if scores["answer"] >= 0.60:
            scores["resource"] -= 0.20
        return {k: max(0.0, v) for k, v in scores.items()}

    def classify_one(self, msg: Message, prev_question: Message | None = None) -> Verdict:
        scores = self.score(msg, prev_question)
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        top, top_score = ranked[0]
        second_score = ranked[1][1]
        evidence = [f"{k}={v:.2f}" for k, v in ranked[:3] if v > 0]
        if top_score <= 0.0:
            return Verdict("social", 0.30, ["no signal -> default social"], "rules")
        confidence = top_score / (top_score + second_score + 0.20)
        if confidence < self.llm_threshold and self.llm is not None:
            hint = f"上一问：{truncate(prev_question.content, 40)}" if prev_question else ""
            llm_result = self.llm.classify(msg.text, hint)
            if llm_result is not None:
                intent, llm_conf, reason = llm_result
                if llm_conf >= confidence:
                    return Verdict(intent, llm_conf, evidence + [f"llm:{reason}"], "llm")
        return Verdict(top, confidence, evidence, "rules")

    # -- batch -----------------------------------------------------------
    def classify_many(self, messages: Sequence[Message]) -> list[Message]:
        """Order-aware annotation of a whole stream (context matters for answers)."""
        ordered = sorted(messages, key=lambda m: m.timestamp)
        pending: Message | None = None  # last question still waiting for a reply
        for msg in ordered:
            # a new question window starts when the pending one is too old
            if pending is not None:
                age = (msg.timestamp - pending.timestamp).total_seconds() / 60
                if age > self.question_window:
                    pending = None
            verdict = self.classify_one(msg, pending)
            msg.intent = verdict.intent
            msg.confidence = round(verdict.confidence, 4)
            msg.classifier = verdict.method
            if verdict.intent == "question":
                pending = msg
            elif verdict.intent == "answer" and pending is not None:
                pending = None
            log.debug("%s %s -> %s (%.2f) %s", msg.msg_id, truncate(msg.text, 30),
                      verdict.intent, verdict.confidence, verdict.evidence[:2])
        return ordered


# ---------------------------------------------------------------------------
# Evaluation — the number that goes in the deliverable
# ---------------------------------------------------------------------------
def evaluate(messages: Sequence[Message], labels: dict[str, str]) -> dict:
    """Accuracy, macro-F1 and a confusion matrix over labelled messages."""
    pairs = [(m.intent or "", labels[m.msg_id]) for m in messages if m.msg_id in labels]
    if not pairs:
        return {"n": 0, "accuracy": 0.0, "macro_f1": 0.0, "per_class": {}, "confusion": {}}

    n = len(pairs)
    correct = sum(1 for pred, gold in pairs if pred == gold)
    labels_sorted = sorted({gold for _, gold in pairs} | {pred for pred, _ in pairs})
    per_class: dict[str, dict[str, float]] = {}
    confusion: dict[str, dict[str, int]] = {gold: {} for gold in labels_sorted}
    f1_scores: list[float] = []

    for cls in labels_sorted:
        tp = sum(1 for pred, gold in pairs if pred == cls and gold == cls)
        fp = sum(1 for pred, gold in pairs if pred == cls and gold != cls)
        fn = sum(1 for pred, gold in pairs if pred != cls and gold == cls)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
        support = sum(1 for _, gold in pairs if gold == cls)
        per_class[cls] = {
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "f1": round(f1, 3),
            "support": support,
        }
        if support:
            f1_scores.append(f1)

    for pred, gold in pairs:
        confusion.setdefault(gold, {})
        confusion[gold][pred] = confusion[gold].get(pred, 0) + 1

    acc = correct / n
    macro_f1 = sum(f1_scores) / len(f1_scores) if f1_scores else 0.0
    majority = max((sum(1 for _, gold in pairs if gold == cls) for cls in labels_sorted), default=0) / n
    return {
        "n": n,
        "accuracy": round(acc, 4),
        "macro_f1": round(macro_f1, 4),
        "majority_baseline": round(majority, 4),
        "per_class": per_class,
        "confusion": confusion,
    }


def load_labels(path: str | Path) -> dict[str, str]:
    """``labels.jsonl`` rows are ``{"msg_id": ..., "intent": ...}``."""
    return {row["msg_id"]: row["intent"] for row in read_jsonl(path)}


def print_report(report: dict) -> str:
    """Render an evaluation report as a compact markdown table (used by the CLI)."""
    lines = [
        f"- messages evaluated: **{report['n']}**",
        f"- accuracy: **{report['accuracy']:.1%}** (majority-class baseline {report['majority_baseline']:.1%})",
        f"- macro F1: **{report['macro_f1']:.3f}**",
        "",
        "| intent | precision | recall | F1 | support |",
        "|---|---|---|---|---|",
    ]
    for cls, row in sorted(report["per_class"].items()):
        lines.append(
            f"| {cls} | {row['precision']:.2f} | {row['recall']:.2f} | {row['f1']:.2f} | {row['support']} |"
        )
    return "\n".join(lines)
