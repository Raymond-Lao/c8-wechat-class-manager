---
name: submission-tracker
description: 从群文件消息中检测挑战提交、按 (学生×挑战) 归并、比对必交清单得出"完整/不齐/未交"，并输出提交矩阵与缺交清单。当需要回答"谁交了、谁没交、谁缺哪份"时使用。
---

# submission-tracker（Layer 2：提交追踪）

## 何时触发

- "C4 还有谁没交？" / "张三提交了哪些挑战？"
- 每周截止后需要一份提交矩阵
- 需要区分"完全没交"和"交了但少交一份"

## 输入

- `Message[]`（需已分类）
- `config/challenges.yaml → required_kinds`（每个挑战必交的交付物类型）

## 输出

```json
{
  "submission_id": "sub_S02_C2_20261101",
  "student_name": "张雨桐",
  "challenge_id": "C2",
  "files": [{"name": "张雨桐_C2_产出.md", "type": "file"}],
  "status": "incomplete",
  "required_kinds": ["产出", "AI日志", "拿来说明"],
  "present_kinds": ["产出"],
  "missing_kinds": ["AI日志", "拿来说明"]
}
```

矩阵（学生 × 挑战）：`✅ 完整` / `⚠️ 文件不齐` / `— 未提交`。

## 归并规则

1. 只认 `姓名_C编号_类型` 命名的附件（命名不规范 = 老师看不见 = 等于没交，这正是要暴露的问题）
2. 同一 (学生, 挑战) 在 48h 窗口内的多个文件合并为一次提交
3. 间隔 > 48h 视为补交，单独成条
4. 纯文字说"我交了"但没有附件 → 记 `claimed_no_file`，交给预警，不伪造提交

## 调用

```bash
python -m wcm.cli detect                      # 摘要 + 矩阵
python -m wcm.cli detect --challenge C4       # 只看 C4 缺交
python -m wcm.cli detect --output data/out/submissions.json
```

## 典型误判与处理

| 现象 | 原因 | 处理 |
|---|---|---|
| 明明交了却显示未交 | 文件名不含 `_C5_` | 输出"命名不规范"提示，不静默修正 |
| 一次提交拆成两条 | 跨午夜超过 48h | 调 `submission_window_hours` |
| 学生用助教邮箱交 | 群里没有附件 | `claimed_no_file` 预警，人工确认 |
