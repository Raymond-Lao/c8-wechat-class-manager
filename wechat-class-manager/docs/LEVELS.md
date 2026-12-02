# 挑战等级映射 · LEVELS

> 对照《C8 WeChat Class Management Challenge》的四级任务与 KSTAR 认知层次，
> 说明每一级在本仓库里由什么代码承担、用什么证据验收。

## L1 数据桥接（Bronze · 感知 Perception）

| 验收标准（原文） | 本仓库实现 | 证据 |
|---|---|---|
| 从本地微信数据提取 ≥100 条群消息 | `wcm/bridge.py` 三种适配器 | 705 条（`data/out/summary.json`） |
| 输出符合 JSON schema | `wcm/schema.py` + `schemas/message.schema.json` | `validate_messages()` = 0 errors |
| 区分文本/文件/图片等类型 | `_coerce_type()` 折叠微信数字码 | text/file/link/image/voice/system 六类 |
| CLI 可重复运行、支持时间范围 | `wechat_bridge.py --days N` | 7d=116 与 7d=116 一致，35d=562 |

交付物：`wechat_bridge.py`、`data/messages.jsonl`、`SETUP.md`、AI 日志。

## L2 分类与信号（Silver · 理解 Comprehension）

| 验收标准 | 实现 | 证据 |
|---|---|---|
| 分类器准确率 > 70% | 规则引擎 + LLM 兜底 | 96.6%（宏 F1 0.941，基线 45.2%） |
| 检测 ≥5 个提交事件 | `SubmissionDetector` | 96 个提交（91 完整 / 5 不齐） |
| 提取 ≥10 个 Q&A 对 | `QAExtractor` | 30 对，平均质量 0.80 |
| 模块可独立运行也可 pipeline | 每个模块只依赖 schema/config | `tests/test_layer2.py::StandaloneModuleTest` |

交付物：`classifier.py` / `linker.py` / `detector.py` / `qa.py`、`data/out/submissions.json`、`qa_pairs.json`。

## L3 Agent Skill 封装（Gold · 应用 Application）

| 验收标准 | 实现 | 证据 |
|---|---|---|
| 每个 Skill 可被 Agent 通过 SKILL.md 识别 | 6 个子 Skill + 1 个伞状 Skill | `python -m wcm.cli skills` |
| **Skill 可被 runtime 注册（v0.3）** | `skills/*/skill.json` + `wcm/registry.py` | 6/6 通过校验；`skills --json` 输出注册清单 |
| Property Graph 存 ≥20 学生 × 8 挑战 | SQLite 邻接表 + 8 类边 | 835 节点 / 1429 边 |
| 自然语言查询 ≥5 类问题 | 8 类意图路由 | `python -m wcm.cli demo` 全部命中 |
| 代码有测试且通过 | 168 个 unittest | `python -m unittest discover -s tests` |

交付物：完整的 `skills/` 目录、`wcm/graph.py`、`wcm/query.py`、`docs/DEMO_QUERIES.md`。

## L4 闭环系统（Platinum · 创造 Creation）

| 验收标准 | 实现 | 证据 |
|---|---|---|
| Watcher 增量处理不重复 | checkpoint + upsert 幂等 | tick1=665, tick2=40, tick3=0 |
| Alert ≥3 种预警正确触发 | 6 条规则 | overdue / silent_student / claimed_no_file / activity_drop，实测 4 类 |
| Report 自动生成结构完整周报 | 6 节 Markdown + JSON 快照 | `data/out/report_2026-12-01.md` |
| Dashboard ≥5 维度 | 6 个 API + 单页前端 | `http://127.0.0.1:8765` |
| 系统端到端可运行 + 部署文档 | `SETUP.md` + `ARCHITECTURE.md` | `python -m wcm.cli verify` |
| **降级场景有实测（v0.3）** | 命名丢失 / 无引用 / 噪声 / ×7 规模 | `docs/STRESS.md`，结论由测量结果生成 |
| **脱敏后指标不降（v0.3）** | 一致假名 + 角色假名 + PII 清洗 | 提交 96→96、完整 91→91、泄漏 0 |
| **可被他人独立验收（v0.3）** | `scripts/verify_all.*` + `docs/ACCEPTANCE.md` | 别人 15 分钟签字，含 3 个"不能作弊"检查 |

## KSTAR 对应

| Level | KSTAR | 认知层次 | 在本系统里的具体动作 |
|---|---|---|---|
| Bronze | K → S | 感知 | 把消息流变成结构化事件（谁、何时、什么类型） |
| Silver | S → T | 理解 | 判定意图、归属挑战、识别提交与问答 |
| Gold | T → A | 应用 | 封装成 Agent 可调用的 Skill，建立可查询的记忆 |
| Platinum | A → R → K | 创造 | 监控→预警→报告→反馈，用 ΔR 校准下一轮 |

**这不是巧合**：`wcm/pipeline.py` 的顺序（load → classify → link → detect → qa →
graph → alerts）就是一次 KSTAR 循环；L4 的 `watcher` 把这条循环变成周期函数。

## 自评（诚实版）

| 项 | 自评 | 理由 |
|---|---|---|
| L1 | 达标 | 适配器 3 种，schema 有校验；但未在真实微信 DB 上跑通（无环境） |
| L2 | 超出 Bronze/Silver | 有金标评估、有混淆矩阵、有已知弱点清单 |
| L3 | 达标 Gold | 图与查询真实可用；SKILL.md 是文档规范而非可执行 manifest（Agent 需读文档调用 CLI） |
| L4 | 接近 Platinum | watcher/alerts/report/dashboard 均可运行；尚未连续运行 1 周真实数据（无真实环境），用 4 次切片回放代替 |
