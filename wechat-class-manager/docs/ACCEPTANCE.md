# 独立验收单 · ACCEPTANCE

> 目的：让**别人**（不是作者）在 15 分钟内独立判断这个系统是否真的能跑、数字是否真的对。
> 这份单子是给评审/助教签字用的，不是给我自己看的。
>
> 原则：**每个勾都要由执行者自己打**。作者的自述不算证据。

---

## 0. 前置

| 项 | 要求 | 实际 |
|---|---|---|
| Python | 3.10+（`python --version`） | ______ |
| 操作系统 | Windows / macOS / Linux | ______ |
| 网络 | 不需要（除非启用 LLM 兜底） | ______ |
| 执行人 | 与作者不同的人 | ______ |
| 日期 | — | ______ |

---

## 1. 一键跑通（约 60 秒）

```bash
# Windows
powershell -ExecutionPolicy Bypass -File scripts/verify_all.ps1
# macOS / Linux
bash scripts/verify_all.sh
```

| # | 检查 | 期望 | 实际 | √ |
|---|---|---|---|---|
| 1.1 | 脚本最终输出 | `ALL CHECKS PASSED` | | ☐ |
| 1.2 | 7 个步骤全部 `ok` | 无 `FAILED` | | ☐ |
| 1.3 | 产物目录 | `data/out/` 出现 ≥10 个文件 | | ☐ |

---

## 2. 逐项复核（不看我的说法，看输出）

| # | 命令 | 你要看什么 | 期望 | 实际 | √ |
|---|---|---|---|---|---|
| 2.1 | `python -m wcm.cli lint` | 配置与名单 | `✅ config ok`，20 学生 / 8 挑战 | | ☐ |
| 2.2 | `python -m wcm.cli classify` | 分类准确率 | 准确率 > 70%，宏 F1 ≥ 0.60 | | ☐ |
| 2.3 | `python -m wcm.cli detect` | 提交矩阵 | 20 行 × 8 列；`✅/⚠️/—` 三种 | | ☐ |
| 2.4 | `python -m wcm.cli detect --challenge C4` | 缺交清单 | 能区分「未提交」与「文件不齐」 | | ☐ |
| 2.5 | `python -m wcm.cli qa --top 5` | 问答对 | 每条答案都在回答对应问题 | | ☐ |
| 2.6 | `python -m wcm.cli ask "C4 还有谁没交？"` | 自然语言 | 返回 Markdown 表格 | | ☐ |
| 2.7 | `python -m wcm.cli ask "帮我写一首诗"` | 边界行为 | **明确说不会**，不编造统计 | | ☐ |
| 2.8 | `python -m wcm.cli report --days 7` | 周报 | 6 节，含完成率表与建议 | | ☐ |
| 2.9 | `python -m wcm.cli skills` | Skill manifest | 6 个，全部校验通过 | | ☐ |
| 2.10 | `python -m wcm.cli verify` | 验收 | `PASS 24/24` | | ☐ |
| 2.11 | `python -m unittest discover -s tests` | 测试 | `OK`（≥150 用例） | | ☐ |

---

## 3. 三个「不能作弊」的检查（重点）

| # | 检查 | 怎么做 | 为什么重要 | √ |
|---|---|---|---|---|
| 3.1 | **幂等性** | 连跑两次 `python -m wcm.cli pipeline`，比较 `data/out/summary.json` 的 `graph.total_nodes/total_edges` | 增量系统最容易在重放时膨胀 | ☐ |
| 3.2 | **增量性** | `python -m wcm.cli watch --demo-slices 4`，最后一次 tick 的 `new_messages` 应为 0 | 「不重复处理」只能靠重放验证 | ☐ |
| 3.3 | **脱敏可用性** | `python -m wcm.cli redact` 后按 README 的 `WCM_STUDENTS/WCM_TEACHERS` 跑 pipeline | 证明「脱敏不等于废掉数据」 | ☐ |

---

## 4. 抽样人工核对（10 分钟，最能发现问题）

从 `data/messages.jsonl` 里随机抽 **20 条**，对照 `data/labels.jsonl` 与系统输出：

| 检查 | 抽 20 条，数错的 | 容忍 | √ |
|---|---|---|---|
| 4.1 意图标注是否合理 | ____ / 20 | ≤ 3 | ☐ |
| 4.2 挑战归属是否正确 | ____ / 20 | ≤ 4 | ☐ |
| 4.3 提交完整性是否正确 | ____ / 10 个提交 | ≤ 1 | ☐ |
| 4.4 问答是否真的在回答 | ____ / 10 对 | ≤ 2 | ☐ |

> 抽样方法：`python -m wcm.cli annotate --sample 20` 生成 CSV，逐个看 `predicted_intent`
> 是否合理（不要把它当金标，只是抽样）。

---

## 5. 边界与诚实性核对（看文档，不看代码）

| # | 问题 | 期望答案 | 实际 | √ |
|---|---|---|---|---|
| 5.1 | 数据是真实的吗？ | 明确写「脱敏回放语料」 | | ☐ |
| 5.2 | 96.6% 代表什么？ | 明确写「in-distribution，不等于真实班级」 | | ☐ |
| 5.3 | 有没有假装做了微信写回？ | 明确写「v1 不做」 | | ☐ |
| 5.4 | 有没有把「未验证」写成「已完成」？ | AAR 里有「没完成什么」 | | ☐ |

---

## 6. 签字

| 角色 | 姓名 | 结论（通过 / 有条件通过 / 不通过） | 日期 |
|---|---|---|---|
| 执行人 | | | |
| 复核人（助教/同伴） | | | |

**有条件的通过**请写清楚条件，例如：
> 「pipeline / 查询 / 周报可通过；但真实数据未校准，需在 W1 补齐 150 条人工标注后再复核。」

---

## 7. 如果失败了，先看这三处

| 症状 | 先检查 |
|---|---|
| `no message stream at ...` | 是否先跑了 `python data/gen_demo.py` |
| 中文乱码 | `PYTHONIOENCODING=utf-8`（脚本已设置） |
| `database is locked` | 是否同时跑了两个 watcher / 两个 verify |
| 准确率明显低于 70% | 是否用了 `--use-llm true` 但没配 key（会回退，不应更低）；或语料被改动 |
