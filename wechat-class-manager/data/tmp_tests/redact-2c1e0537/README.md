# 脱敏语料（可提交）

来源：`Elite20 AI+X 2026秋季班` 的真实导出，经 `python -m wcm.cli redact` 处理。
共 **705** 条消息。

## 做了什么

- 姓名 → 稳定假名（同学A/B/…）：同一个人始终是同一个假名，因此提交归并、问答配对、图谱关系仍然有效；
- wxid → `wx_alias_NNN`；教师/助教 → 教师1 / 助教1；
- 正文与文件路径中的手机号/邮箱/身份证 → `[手机号]` / `[邮箱]` / `[身份证]`；
- 名单去掉 `skill_tags`（20 人班级里标签组合可反推到个体）。

本次处理命中：姓名替换 535 次、手机号 0 次、
邮箱 0 次、身份证 0 次。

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
