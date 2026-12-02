"""Redaction — turn a real export into something that may be committed.

The privacy rule in this project is "real data stays local".  That is safe but it
also means nobody can ever *see* the system working on real data.  Redaction resolves
the tension:

    real export (local)
        -> wcm redact      consistent pseudonyms + PII scrub
        -> data/redacted/  a corpus you may commit, share, and demo on

Two properties matter, and both are tested:

1. **Consistency** — the same person always maps to the same pseudonym, so
   submissions, Q&A pairing and the graph still work after redaction.
2. **Irreversibility without the map** — the mapping file is written separately and
   is git-ignored; the redacted corpus alone cannot be re-identified.

What it does NOT do: it does not remove *stylistic* fingerprints (a student who always
writes in a certain way is still guessable to their classmates).  Say so in the README
it writes, instead of pretending the data is anonymous.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from .config import Config
from .schema import Message
from .util import CST, ensure_dir, get_logger, project_root, write_json, write_jsonl, write_text

log = get_logger("wcm.redact")

# Chinese surnames used to build stable pseudonyms: 同学A..同学Z, then 同学A2...
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")


def _alias(index: int) -> str:
    letter = chr(ord("A") + index % 26)
    suffix = "" if index < 26 else str(index // 26)
    return f"同学{letter}{suffix}"


class Redactor:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.alias: dict[str, str] = {}
        self._build()

    def _build(self) -> None:
        for idx, stu in enumerate(self.cfg.students):
            self.alias[stu["nickname"]] = _alias(idx)
            self.alias[stu["wechat_id"]] = f"wx_alias_{idx + 1:03d}"
        for idx, tea in enumerate(self.cfg.teachers):
            role = {"teacher": "教师", "assistant": "助教"}.get(tea.get("role", "teacher"), "教师")
            self.alias[tea["nickname"]] = f"{role}{idx + 1}"
            self.alias[tea["wechat_id"]] = f"wx_staff_{idx + 1:03d}"
        self.alias.setdefault("系统", "系统")
        self.alias.setdefault("wx_system", "wx_system")

    # -- text ------------------------------------------------------------
    def scrub_text(self, text: str) -> tuple[str, dict]:
        hits = {"phone": 0, "email": 0, "id_card": 0, "name": 0}
        out = text
        for name, alias in sorted(self.alias.items(), key=lambda kv: -len(kv[0])):
            if name and name in out:
                hits["name"] += out.count(name)
                out = out.replace(name, alias)
        out, n = _PHONE.subn("[手机号]", out)
        hits["phone"] += n
        out, n = _EMAIL.subn("[邮箱]", out)
        hits["email"] += n
        out, n = _ID_CARD.subn("[身份证]", out)
        hits["id_card"] += n
        return out, hits

    def message(self, msg: Message) -> tuple[Message, dict]:
        nick = self.alias.get(msg.sender.nickname, None)
        wid = self.alias.get(msg.sender.wechat_id, None)
        if nick is None:
            # sender not on the roster: stable alias derived from the raw id
            nick = f"成员{abs(hash(msg.sender.wechat_id)) % 1000:03d}"
            self.alias[msg.sender.nickname] = nick
        if wid is None:
            wid = f"wx_unknown_{abs(hash(msg.sender.wechat_id)) % 10000:05d}"
            self.alias[msg.sender.wechat_id] = wid
        content, hits = self.scrub_text(msg.content)
        media = msg.media_ref
        if media:
            media, media_hits = self.scrub_text(str(media))
            for key, value in media_hits.items():
                hits[key] += value
        return replace(msg, sender=replace(msg.sender, nickname=nick, wechat_id=wid),
                       content=content, media_ref=media), hits

    def roster(self, students: Sequence[dict]) -> list[dict]:
        out = []
        for idx, stu in enumerate(students):
            row = dict(stu)
            row["nickname"] = _alias(idx)
            row["wechat_id"] = f"wx_alias_{idx + 1:03d}"
            row["name_en"] = f"Student {idx + 1:02d}"
            row.pop("skill_tags", None)  # can be identifying in a 20-person class
            out.append(row)
        return out


def redact(
    cfg: Config,
    messages: Sequence[Message],
    out_dir: str | Path = "data/redacted",
) -> dict:
    """Write a publishable corpus + a git-ignored mapping file."""
    base = Path(out_dir)
    if not base.is_absolute():
        base = project_root() / base
    ensure_dir(base)
    redactor = Redactor(cfg)

    out_messages = []
    totals = {"phone": 0, "email": 0, "id_card": 0, "name": 0}
    for msg in messages:
        redacted, hits = redactor.message(msg)
        out_messages.append(redacted.to_dict())
        for key, value in hits.items():
            totals[key] += value

    write_jsonl(base / "messages.jsonl", out_messages)
    write_json(base / "students.json", redactor.roster(cfg.students))
    write_json(base / "teachers.json", [
        {"wechat_id": f"wx_staff_{idx + 1:03d}",
         "nickname": {"teacher": f"教师{idx + 1}", "assistant": f"助教{idx + 1}"}.get(tea.get("role", "teacher"), f"教师{idx + 1}"),
         "role": tea.get("role", "teacher")}
        for idx, tea in enumerate(cfg.teachers)
    ])
    write_json(base / "map.json", {
        "warning": "DO NOT COMMIT — this file re-identifies the redacted corpus",
        "generated_from": cfg.group.get("group", {}).get("name"),
        "aliases": redactor.alias,
    })
    write_text(base / "README.md", _readme(cfg, len(out_messages), totals))
    log.info("redacted %d messages -> %s", len(out_messages), base)
    return {
        "messages": len(out_messages),
        "out_dir": str(base),
        "scrubbed": totals,
        "files": ["messages.jsonl", "students.json", "teachers.json", "README.md", "map.json (git-ignored)"],
    }


def _readme(cfg: Config, count: int, totals: dict) -> str:
    return f"""# 脱敏语料（可提交）

来源：`{cfg.group.get("group", {}).get("name")}` 的真实导出，经 `python -m wcm.cli redact` 处理。
共 **{count}** 条消息。

## 做了什么

- 姓名 → 稳定假名（同学A/B/…）：同一个人始终是同一个假名，因此提交归并、问答配对、图谱关系仍然有效；
- wxid → `wx_alias_NNN`；教师/助教 → 教师1 / 助教1；
- 正文与文件路径中的手机号/邮箱/身份证 → `[手机号]` / `[邮箱]` / `[身份证]`；
- 名单去掉 `skill_tags`（20 人班级里标签组合可反推到个体）。

本次处理命中：姓名替换 {totals['name']} 次、手机号 {totals['phone']} 次、
邮箱 {totals['email']} 次、身份证 {totals['id_card']} 次。

## 没做什么（必须知道）

- **没有消除写作风格指纹**：同班同学仍可能从语气猜出是谁。对外分享前请再读一遍抽样内容；
- **没有改时间戳**：时间序列本身可能暴露作息，但改动会破坏所有时效类指标，故保留；
- **映射表 `map.json` 不可提交**（已在 `.gitignore` 中）。丢了它就无法再对照真实身份，
  需要保留时请单独加密存放。

## 用途

把这三份文件指给系统即可复现真实数据上的指标（`WCM_STUDENTS` / `WCM_TEACHERS` 让脱敏语料自带走名单与角色）：

```bash
set WCM_STUDENTS=data/redacted/students.json
set WCM_TEACHERS=data/redacted/teachers.json
python -m wcm.cli pipeline --messages data/redacted/messages.jsonl
python -m wcm.cli annotate --sample 150          # 抽样标注 -> data/annotation/sample.csv
python -m wcm.cli calibrate --import data/annotation/sample.csv --labels data/labels_real.jsonl
```
"""


def redact_file(cfg: Config, source: str | Path, out_dir: str | Path = "data/redacted") -> dict:
    """Convenience wrapper: read a JSONL export, redact it."""
    from .bridge import load_messages

    messages = load_messages(Path(source), cfg=cfg)
    return redact(cfg, messages, out_dir)
