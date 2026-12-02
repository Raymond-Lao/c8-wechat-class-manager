# 李瑞翔 · C8 demo（早期验证物）

> 这不是截图，是**能跑的系统**。三条命令，大约 30 秒，你可以自己得到下面所有数字。
> 代码位置：`wechat-class-manager/`（git 仓库，tag `v0.2.0`）

---

## 一、三条命令

```bash
cd wechat-class-manager
python data/gen_demo.py        # 1) 生成确定性回放语料（705 条消息）
python -m wcm.cli pipeline    # 2) 跑通 L1–L4，产物写入 data/out/
python -m wcm.cli verify      # 3) 24 项验收 + 168 个测试
```

`verify` 的结尾应该长这样：

```
✅ PASS  24/24 checks
```

（Python 3.10+，**无需 pip install**，无需联网。）

---

## 二、它到底能回答什么

```bash
python -m wcm.cli ask "C4 还有谁没交？"
```

```
**C4（技能分享）** 未完成提交 7 条：

| 学生 | 状态 | 说明 |
|---|---|---|
| 刘子涵 | 文件不齐 | 缺 AI日志、拿来说明 |
| 孙嘉怡 | 未提交 | — |
| 何书宁 | 未提交 | — |
| 高远航 | 未提交 | — |
| 谢知微 | 未提交 | — |
| 邓亦舟 | 未提交 | — |
| 蒋南星 | 未提交 | — |
```

```bash
python -m wcm.cli ask "关于 GitHub 的常见问题有哪些？"
```

```
找到 4 条相关问答（主题：GitHub）：

Q1. GitHub 的 issue 模板要自己做吗？
A（陈嘉禾）：不用，但建议开 2–3 个 issue 记录已知问题和后续计划，能体现协作过程。
  质量分 0.85 ｜ 标签 GitHub/模板
...
```

```bash
python -m wcm.cli report --days 7
```

输出一份 6 节的 Markdown 周报（概览 / 完成率 / 活跃 Top5 / 最佳 Q&A / 风险 / 下周建议），
可直接发群。完整 8 个问答的输出现成放在 `wechat-class-manager/docs/DEMO_QUERIES.md`。

---

## 三、系统形状

```
L4  AUTONOMY   watcher → alerts → report → dashboard
L3  MEMORY     SQLite property graph + 8 类自然语言查询
L2  COGNITION  classifier · linker · detector · qa
L1  TRANSPORT  jsonl / chatlog / wechat-cli 三种适配器
```

更细的取舍写在 `wechat-class-manager/ARCHITECTURE.md`（含「为什么不用 Neo4j」
「为什么规则优先」「为什么提交要按 48h 归并」「失败模式与降级」）。

---

## 四、当前实测（`docs/VERIFICATION.md` 自动生成）

| 项 | 结果 | 验收线 |
|---|---|---|
| 消息提取 | 705 条，6 种类型，0 schema 错误 | ≥100，≥3 类型 |
| 分类准确率 | **96.6%**（宏 F1 0.941，基线 45.2%） | >70% |
| 提交检测 | **96** 次（完整 91 / 不齐 5） | ≥5 |
| Q&A | **30** 对，平均质量 0.80 | ≥10 |
| 图谱 | **859** 节点 / **1463** 边（20 学生 × 8 挑战） | ≥20×8 |
| 查询 | **8/8** 命中，8 类意图 | ≥5 类 |
| 预警 | **45** 条，4 类规则 | ≥3 类 |
| 周报 | 6 节 / 158 表格单元 | 结构完整 |
| 看板 | 6 维度 | ≥5 |
| 流水线 | ~350 ms | — |
| 测试 | **152** 通过 | 全绿 |
| 验收 | **24/24** | 全通过 |

---

## 五、你最先该看哪三个文件

1. **`wechat-class-manager/README.md`** —— 是什么、怎么跑、已知局限（第一屏就能判断可信度）；
2. **`wechat-class-manager/docs/VERIFICATION.md`** —— 24 项验收 + 混淆矩阵，所有数字的来源；
3. **`wechat-class-manager/ARCHITECTURE.md`** —— 关键决策与「为什么不选另一个」，看设计能力。

如果只有 3 分钟：打开 **`wechat-class-manager/docs/dashboard_snapshot.html`**（双击即可，离线）。

---

## 六、这份 demo 的边界（必须说清楚）

- **数据是脱敏回放语料**，由 `data/gen_demo.py` 确定性生成，**不含任何真实聊天记录**；
  真实微信数据只走本地，且 `.gitignore` 拦截 `data/messages_real*.jsonl`。
- **96.6% 是 in-distribution 结果**：标签来自生成器真值。它证明「流水线正确」，
  不证明「在任何真实班级都 96.6%」。真实部署第一步是用 100–200 条人工标注重新校准。
- **没有做微信写回**（自动催交/自动回复）：合规与封号风险，v1 明确不做。

这三条不是免责声明，是**验收标准的一部分**：一个不敢说边界的系统，通常也没想清楚边界。
