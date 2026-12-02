# 数据说明 · DATA

## 1. 一句话

仓库里的 `data/messages.jsonl` 是**脱敏回放语料（replay corpus）**，不是任何真实群聊导出。
它由 `data/gen_demo.py` 确定性生成（固定随机种子 + 固定时钟），用于：

1. 让整条流水线（L1–L4）可以在**没有微信环境**的机器上被完整验证；
2. 提供**金标意图标签**（`data/labels.jsonl`），使分类器可被评分而不是被"感觉良好"；
3. 让评审者可以复现 `docs/VERIFICATION.md` 里的每一个数字。

## 2. 它像不像真的

| 维度 | 真实导出 | 回放语料 | 差异影响 |
|---|---|---|---|
| schema | JSONL，字段因工具而异 | 同样的 JSONL schema | 无（normalize 层已抽象） |
| 规模 | 一学期 3k–8k 条 | 705 条 / 6.5 周 / 20 人 | 规模偏小，但足以触发所有规则 |
| 意图分布 | 提交类占比高（这是班级群） | 提交 46% / 闲聊 32% / 其它 22% | 分布偏斜会抬高准确率，故另报宏 F1 |
| 命名规范 | 大量不规范命名 | 全部规范（少数缺件） | **偏低估计**了真实漏检率 |
| 消息类型 | 图片/语音/表情包更多 | 少量 | 图片/语音分类未充分测试 |
| 语言 | 中文 + 方言 + 缩写 | 中文书面 | 词表覆盖不足 |

**所以本语料能证明的是**：流水线结构正确、规则可解释、指标可复现。
**不能证明的是**：在某个真实班级上的准确率就是 96.6%。

诚实结论写在 AAR 里：真实部署第一步必须人工标注 100–200 条消息重新校准词表。

## 3. 隐私替换规则（为什么不能提交真实数据）

1. **个人信息最小化**：真实导出含 wxid、手机号、地理位置、转账记录；这些均不进入 schema。
2. **不复述原文**：报告与问答对只保留片段（≤120 字）且仅本地可见；示例文档中的内容全部来自生成器。
3. **提交前检查**：`.gitignore` 拦截 `data/messages_real*.jsonl`、`data/*_real*.json`、`*.db`。
4. **可删除性**：全部数据在 `data/` 下，`rm -rf data/graph.db data/out` 即清除记忆。

若要在真实班级上线，建议流程：

```
真实导出 → data/messages_real.jsonl（本地，不提交）
        → 人工标注 100 条 → data/labels_real.jsonl
        → python -m wcm.cli classify --labels data/labels_real.jsonl   # 看真实准确率
        → 按混淆矩阵调 config/challenges.yaml 的 signal_keywords 与 classifier 词表
```

## 4. 语料生成器的设计约束

`data/gen_demo.py` 不是随机文本拼盘，它复刻了真实班级群的**结构性行为**：

| 行为 | 生成方式 | 被哪个功能使用 |
|---|---|---|
| 每周一个挑战、周日截止 | `COMPLETED` + 日期递增 | 完成率、截止预警 |
| 截止前集中提交 | 提交时间 = due − rand(0..5) 天 | 提交归并、overdue 预警 |
| 有人只交一部分 | `PARTIAL` 表 | 完整性检查（5 条不齐） |
| 有人逐渐沉默 | `SILENT_AFTER` / `SILENT_SINCE_START` | silent_student 预警 |
| 说"交了"但没附件 | `scenario_daily_noise` | claimed_no_file 预警 |
| 提问→回答（含线程/无线程） | `QUESTION_TEMPLATES` + `ANSWER_TEMPLATES` | 问答配对、FAQ |
| 老师通知与 @所有人 | `ANNOUNCEMENTS` | announcement 分类 |
| 资源链接、图片、语音、系统消息 | `scenario_media` | 类型过滤、分类 |
| C8 尚未开始 | `scenario_upcoming` | "未开始挑战"的显示逻辑 |

## 5. 重新生成

```bash
python data/gen_demo.py       # 确定性：同样的 SEED 与 NOW → 逐字节相同
```

输出：

- `data/messages.jsonl` — 705 条，字段见 `schemas/message.schema.json`
- `data/labels.jsonl` — 705 条金标 `{msg_id, intent}`

改动 `SEED` 或 `NOW` 会改变语料，同时会改变 `docs/VERIFICATION.md` 的数字——
如果要做对比实验，请固定这两个常量。

## 6. 标签的可信度

标签来自生成器的**真值**（它知道每条消息是为哪种意图生成的），因此：

- 优点：无标注噪声，适合做回归测试与规则调试；
- 局限：**不能**用它证明"在真实数据上也能 96.6%"——这是典型的 in-distribution 评估。

这也是为什么 `docs/VERIFICATION.md` 同时给出混淆矩阵和每类指标，并在 AAR-W2 里
把"真实数据校准"列为下一步而不是已完成项。
