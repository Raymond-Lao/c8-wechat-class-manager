"""Optional LLM backend — used only as a *fallback* for low-confidence messages.

The system must work with zero network access (a teacher's laptop, an offline
classroom), so the LLM is strictly optional:

* no ``WCM_LLM_API_KEY``  -> ``available()`` is False, the rule engine answers alone
* key present             -> messages whose rule confidence is below
                             ``llm_threshold`` are escalated, one batched call at a time

Only an OpenAI-compatible ``/v1/chat/completions`` endpoint is assumed, because that
is what local runners (Ollama, vLLM, LM Studio) and every hosted API expose.  The
response parser is deliberately strict: anything unexpected returns ``None`` and the
caller keeps the rule verdict, so a flaky endpoint can never silently change labels.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from .util import get_logger, truncate

log = get_logger("wcm.llm")

SYSTEM_PROMPT = (
    "你是班级微信群消息意图分类器。给定一条消息，只能输出以下标签之一："
    "submission/question/answer/discussion/announcement/resource/social/system。"
    "规则：带文件名或明确说已提交 -> submission；发问 -> question；回答他人提问 -> answer；"
    "围绕同一话题的多轮交流 -> discussion；老师发布含截止/安排 -> announcement；"
    "分享链接/资料 -> resource；日常闲聊 -> social；系统提示 -> system。"
    "只输出 JSON：{\"intent\": \"...\", \"confidence\": 0.0-1.0, \"reason\": \"不超过20字\"}"
)


class LLMBackend:
    """Thin, failure-tolerant client for an OpenAI-compatible chat endpoint."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: int = 20,
    ) -> None:
        self.base_url = (base_url or os.environ.get("WCM_LLM_BASE_URL") or "http://127.0.0.1:11434/v1").rstrip("/")
        self.api_key = api_key or os.environ.get("WCM_LLM_API_KEY") or ""
        self.model = model or os.environ.get("WCM_LLM_MODEL") or "qwen2.5:7b-instruct"
        self.timeout = timeout
        self._failures = 0

    def available(self) -> bool:
        return bool(self.api_key) and self._failures < 3

    def classify(self, text: str, hint: str = "") -> tuple[str, float, str] | None:
        """Return ``(intent, confidence, reason)`` or ``None`` when unavailable/failed."""
        if not self.available():
            return None
        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 80,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"{hint}\n消息：{truncate(text, 200)}"},
            ],
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"]
            parsed = _extract_json(content)
            intent = str(parsed.get("intent", "")).strip().lower()
            if intent not in _ALLOWED:
                raise ValueError(f"unexpected intent {intent!r}")
            confidence = float(parsed.get("confidence", 0.7))
            return intent, max(0.0, min(1.0, confidence)), str(parsed.get("reason", ""))[:40]
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError) as exc:
            self._failures += 1
            log.warning("LLM fallback failed (%s), keeping rule verdict", exc)
            return None


_ALLOWED = {"submission", "question", "answer", "discussion", "announcement", "resource", "social", "system"}


def _extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (models love markdown fences)."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start : end + 1])
