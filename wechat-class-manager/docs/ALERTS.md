# 预警规则 · ALERTS

预警的目标不是"多"，而是"每条都能被行动"。因此每条预警都带：
**谁、什么、证据、建议动作**，并可按阈值静音。

## 规则一览

| 类型 | 触发条件 | 粒度 | 默认阈值 | 等级 | 建议动作 |
|---|---|---|---|---|---|
| `deadline_soon` | 挑战距截止 ≤ N 天且该生无完整提交 | 学生×挑战 | `deadline_warning_days: 3` | ≤1 天 high，否则 medium | 私信提醒补齐必交项 |
| `overdue` | 已过截止日仍无完整提交（30 天内） | 学生×挑战 | 30 天回溯 | high | 登记补交或在周会说明 |
| `silent_student` | 连续 N 天无发言 | 学生 | `silent_days: 7` | ≥2N 天 high | 先私下问"卡在哪"，不公开点名 |
| `claimed_no_file` | 群里说"交了"但 48h 内无附件 | 学生×挑战 | 归并窗口 | medium | 回一句"麻烦重发文件" |
| `low_completion` | 已截止挑战的完整提交率 < X% | 挑战 | `low_completion_threshold: 0.3` | <X/2 high | 排查是门槛过高还是命名没说清 |
| `activity_drop` | 本周发言 < 前四周均值 × ratio | 学生 | `activity_drop_ratio: 0.5`，基线需 ≥3 条/周 | medium | 按 KSTAR ΔE 先关怀再催 |

## 为什么不做"越多越好"

真实班级里，20 人 × 8 挑战的笛卡尔积是 160 个格子。如果每个空格都报一条预警，
老师第一天就会关掉通知。因此：

1. **合并同因**：`low_completion` 按挑战汇总，不按学生；
2. **只在决策点报**：`deadline_soon` 只在截止前 3 天出现，不是从发布日就开始催；
3. **未开始的挑战不报**：C8 还没开始就报"覆盖率 0%"是噪音（代码里用 `due > now` 排除）；
4. **沉默与缺交分开**：沉默是"人不见了"，缺交是"东西没到"，处理方式不同。

## 样本（当前语料，截至 2026-12-01）

```json
{
  "alert_id": "deadline_soon:S08:C7",
  "type": "deadline_soon",
  "severity": "medium",
  "subject": "周牧之 / C7",
  "message": "C7（内容传播）还有 2.9 天截止，周牧之 尚未完整提交",
  "evidence": {
    "challenge": "C7",
    "student": "周牧之",
    "due": "2026-12-04",
    "days_left": 2.92,
    "submitted_kinds": []
  },
  "created_at": "2026-12-01T23:29:00+08:00",
  "suggested_action": "私信提醒 周牧之 补齐 C7 的 产出、AI日志、拿来说明"
}
```

## 调参建议

| 想让预警变少 | 改法 |
|---|---|
| 少报截止 | `deadline_warning_days: 1` |
| 少报沉默 | `silent_days: 14` |
| 少报活跃下降 | `activity_drop_ratio: 0.3` |
| 少报完成率 | `low_completion_threshold: 0.15` |
| 完全不想要某类 | 在 `AlertEngine.run()` 里注释对应行（一行一个规则，互不耦合） |

## 已知误报来源

1. **学生用邮箱交作业** → `claimed_no_file`（这是真问题，不是误报：群里确实没有文件）
2. **考试周全组沉默** → `silent_student` 批量触发（建议考试周临时调高阈值）
3. **改名** → 提交记到 `unmapped sender`，可能同时产生"未提交"误报（需同步名单）
4. **深夜提交跨午夜** → 如果超过 `submission_window_hours` 会被拆成两次提交

## 验证方式

```bash
python -m wcm.cli alerts                      # 当前全部预警（Markdown）
python -m wcm.cli alerts --output data/out/alerts.md
python -m unittest discover -s tests -p "test_layer4.py"   # 6 条规则的构造用例
```
