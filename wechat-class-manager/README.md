# wechat-class-manager

> 把一个微信群，变成一个 Agent 可调用的班级管理系统。
> 不替换微信——让 Agent 能读懂、追踪、行动群里发生的一切。

[![python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![deps](https://img.shields.io/badge/dependencies-none-brightgreen)](requirements.txt)
[![tests](https://img.shields.io/badge/tests-168%20passed-brightgreen)](tests)
[![verify](https://img.shields.io/badge/acceptance-17%2F17-brightgreen)](docs/VERIFICATION.md)

---

## 这是什么

Elite20 班级群里每周发生几百条消息：提交、提问、答疑、通知、闲聊。
老师的管理动作是"往上翻、靠记忆、凭感觉"。

本项目在消息流上加一层智能层，回答四个问题：

| 老师的真实问题 | 系统的答案 |
|---|---|
| 谁交了？谁没交？谁少交一份？ | 提交矩阵 + 缺交清单（区分"没交"和"文件不齐"） |
| 谁在问什么？哪些问题被反复问？ | 32 条 Q&A 沉淀 + 主题化 FAQ |
| 谁掉队了？谁在帮别人？ | 6 类预警 + MENTORED 关系图 |
| 这周到底发生了什么？ | 一页纸周报 + 本地看板 |

## 三层架构（+ 一层闭环）

```
L4  AUTONOMY   watcher → alerts → report → dashboard         (自动运行)
L3  MEMORY     property graph + 8 类自然语言查询               (可查询)
L2  COGNITION  classifier · linker · detector · qa            (能理解)
L1  TRANSPORT  jsonl / chatlog / wechat-cli 三种适配器          (能取数)
```

详见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 三步跑通（零依赖）

```bash
python data/gen_demo.py          # 生成确定性回放语料（705 条消息，20 学生 × 8 挑战）
python -m wcm.cli pipeline       # 跑通 L1–L4，产物写入 data/out/
python -m wcm.cli verify         # 24 项验收 + 168 个单测，输出 docs/VERIFICATION.md
```

看板（本地，无 CDN、无构建）：

```bash
python -m wcm.cli dashboard --port 8765          # 实时：http://127.0.0.1:8765
python -m wcm.cli dashboard --snapshot docs/dashboard_snapshot.html   # 静态快照，可离线发给老师
```

静态快照已随仓库提供：[docs/dashboard_snapshot.html](docs/dashboard_snapshot.html)（数据内联，双击即开）。

## 常用命令

| 命令 | 作用 |
|---|---|
| `python wechat_bridge.py --group "群名" --days 7 --output data/messages.jsonl` | 提取并标准化消息流 |
| `python -m wcm.cli classify` | 分类 + 准确率/宏 F1/混淆矩阵 |
| `python -m wcm.cli detect --challenge C4` | 提交矩阵与 C4 缺交清单 |
| `python -m wcm.cli qa --top 10` | 抽取问答对 |
| `python -m wcm.cli ask "C4 还有谁没交？"` | 自然语言查询 |
| `python -m wcm.cli demo` | 跑 8 个演示问题 |
| `python -m wcm.cli report --days 7 --save` | 生成周报 Markdown |
| `python -m wcm.cli watch --ticks 1` | 增量监控一次（可 cron/计划任务） |
| `python -m wcm.cli alerts` | 预警清单 |
| `python -m wcm.cli skills --json` | 输出可被 Agent 注册的 manifest（6 个 Skill） |
| `python -m wcm.cli annotate --sample 150` | 抽样生成标注表（Excel 填 gold_intent） |
| `python -m wcm.cli calibrate --import data/annotation/sample.csv` | 真实数据校准 + 词表建议 |
| `python -m wcm.cli stress` | 降级与规模压测 → `docs/STRESS.md` |
| `python -m wcm.cli redact` | 脱敏导出（可提交的真实语料） |
| `python -m wcm.cli lint` | 配置校验 |

## 实测结果（可复现）

在 705 条消息、20 名学生、8 个挑战的回放语料上：

| 指标 | 结果 | 验收线 |
|---|---|---|
| 分类准确率 | **96.6%**（多数类基线 45.2%） | > 70% |
| 宏平均 F1 | **0.94** | ≥ 0.60（自设） |
| 检测提交 | **96** 次（完整 91 / 文件不齐 5） | ≥ 5 |
| 抽取 Q&A | **30** 对，平均质量 0.80 | ≥ 10 |
| 属性图规模 | **859 节点 / 1463 边** | ≥ 20 学生 × 8 挑战 |
| 自然语言查询 | **8/8** 命中，覆盖 8 类意图 | ≥ 5 类 |
| 预警 | **45** 条，覆盖 4 种规则 | ≥ 3 种 |
| 流水线耗时 | **~350 ms** | — |
| 单元测试 | **168 passed** | 全通过 |
| 降级实测 | 命名丢失：完整提交 91→29；无引用：问答 30→30；+10% 噪声：准确率 −0.4% | 有测量、有结论 |
| 规模 4935 条 | L2 端到端 **457 ms**（线性，约 93 ms/千条） | — |
| 脱敏往返 | 提交 96→96、完整 91→91，泄漏姓名 **0** | 隐私不牺牲指标 |
| Skill manifest | **6/6** 通过校验（module/triggers/boundaries） | 可被 Agent 注册 |

> 数字的生成方式与局限写在 [docs/VERIFICATION.md](docs/VERIFICATION.md) 与 [docs/DATA.md](docs/DATA.md)：
> 语料是脱敏回放语料，标签是生成器真值，因此 96.6% 代表**流水线正确**，不代表在真实班级上必然如此。
> 真实部署第一步是用 100–200 条人工标注重新校准——工具已经准备好了：
> `python -m wcm.cli annotate --sample 150` → 填表 → `calibrate` 出误差分析与词表建议。
> 没有真实数据也能验证「脱敏后指标不变」（`redact` + `WCM_STUDENTS`），报告在 [docs/STRESS.md](docs/STRESS.md)。

## 目录结构

```
wechat-class-manager/
├── README.md                  ← 你在这里
├── SETUP.md                   安装、接入真实微信、定时运行、排错
├── ARCHITECTURE.md            分层设计、决策与取舍、失败模式
├── SKILL.md                   伞状 Skill（Agent 入口）
├── skills/                    6 个可独立调用的子 Skill
│   ├── wechat-bridge/         L1 数据桥接
│   ├── msg-classifier/        L2 意图分类
│   ├── submission-tracker/    L2 提交追踪
│   ├── qa-sink/               L2 问答沉淀
│   ├── student-profile/       L3 学生画像
│   └── class-report/          L4 报告与看板
├── scripts/                   一键验收（verify_all.ps1 / .sh）
├── wcm/                       实现（纯标准库）
│   ├── bridge.py              L1 三种适配器 + 归一化
│   ├── classifier.py          L2 规则分类器 + 评估
│   ├── linker.py              L2 挑战关联（文件名 → 显式 → 关键词 → 继承）
│   ├── detector.py            L2 提交归并 + 完整性
│   ├── qa.py                  L2 问答配对（线程/时间/主题重叠）
│   ├── graph.py               L3 SQLite 属性图（upsert 幂等）
│   ├── query.py               L3 8 类意图路由
│   ├── watcher.py             L4 增量监控 + checkpoint
│   ├── alerts.py              L4 6 条预警规则
│   ├── report.py              L4 周报/月报
│   ├── dashboard.py           L4 本地看板（http.server）
│   ├── pipeline.py            编排（唯一 Context 来源）
│   ├── verify.py              24 项验收脚本
│   ├── registry.py            Skill manifest 校验/注册（skills --json）
│   ├── annotate.py            抽样标注 + 真实数据校准 + 词表建议
│   ├── stress.py              降级与规模压测
│   ├── redact.py              脱敏（一致假名，隐私-可用性可验证）
│   └── cli.py                 CLI
├── config/                    挑战定义、群配置、路由阈值
├── schemas/                   JSON Schema + 属性图领域模型
├── data/
│   ├── gen_demo.py            确定性语料生成器
│   ├── messages.jsonl         回放语料（脱敏）
│   ├── labels.jsonl           金标意图
│   └── students.json          名单
├── tests/                     168 个单元/集成测试
└── docs/                      验收记录 / 数据说明 / 查询演示 / 预警规则 / 压测 / 校准 / 独立验收单
```

## 设计决策速览

| 决策 | 选择 | 理由 |
|---|---|---|
| 图存储 | SQLite 邻接表，不用 Neo4j | 教师笔记本无 Docker；一学期仅 10³–10⁴ 节点；单文件可备份 |
| 分类 | 规则优先 + LLM 兜底 | 离线可用、0 成本、每条判定可解释；LLM 只处理 <0.55 的低置信样本 |
| 提交判定 | 48h 窗口归并 + 必交清单比对 | 真实行为是分多次上传；单条判定会产生大量误报 |
| 预警 | 6 条规则、阈值全在配置里 | 老师能自己调噪音，不写代码 |
| 记忆 | upsert + `UNIQUE(type,src,dst)` | watcher 崩溃重启重放不膨胀 |
| 前端 | `http.server` + 单页 HTML | 需要 `npm install` 的方案在老师机器上活不下来 |

## 数据与隐私

- 仓库内的消息是**脱敏回放语料**，由 `data/gen_demo.py` 确定性生成，不含任何真实个人信息。
- 真实微信数据只走本地：导出 → `data/messages_real.jsonl`（已被 `.gitignore` 拦截）→ 本地处理。
- 全部记忆在 `data/graph.db`，删掉即清除。详见 [docs/DATA.md](docs/DATA.md)。

## 测试

```bash
python -m unittest discover -s tests -v      # 168 个用例
python -m unittest discover -s tests -p "test_layer2.py"   # 只测分类/检测/问答
python -m unittest discover -s tests -p "test_layer4.py"   # 只测预警/报告/看板/watcher
```

测试覆盖：schema 校验、三种适配器、分类规则与准确率、挑战关联、提交归并、
问答配对、图 CRUD 与幂等、8 类查询、6 条预警规则、周报结构、看板 HTTP 端点、
watcher 增量与失败不推进 checkpoint。

## 已知局限（不藏）

1. **未在真实微信导出上验证**：三种适配器有单元测试，但没有可用的真实 DB 环境；
   真实语义准确率需人工标注后重新评估。
2. **图片/语音未做内容理解**：只作为类型过滤，不解析图片内文字或语音转写。
3. **Skill 已有可执行 manifest，但未对接具体 runtime 的 hooks**：`skills/*/skill.json` 可被注册与校验，
   OpenClaw/Claude Code 的注册适配层仍需按各 runtime 的格式再写一层（v0.3 未做）。
4. **群昵称改名会导致匹配失败**：故意不猜（猜错比漏记更糟），需同步名单。
5. **单机单进程**：未做多 watcher 并发控制（SQLite WAL 只能兜住一部分）。

## 许可

MIT，见 [LICENSE](LICENSE)。第三方工具的引用与取舍见
`../李瑞翔_C8_拿来说明.md` 与 [LICENSE](LICENSE) 的 THIRD-PARTY NOTICE 段。
