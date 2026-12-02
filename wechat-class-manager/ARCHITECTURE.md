# 系统架构 · ARCHITECTURE

> 一句话：**给已有的微信群装一套智能楼宇管理系统**——不拆楼（不替换微信），在管线上装传感器（L1），连到控制中心（L2/L3），运行管理程序（L4）。

## 1. 为什么是这个形状

微信群的现实：它是中国大学课程管理的事实标准，但它只是一个**消息流**。
老师真正需要的不是"另一个聊天工具"，而是四个问题的答案：

1. 谁交了？谁没交？谁交了但少交一份？
2. 谁在问什么？哪些问题被反复问？
3. 谁掉队了？谁在帮别人？
4. 这周到底发生了什么？（一页纸）

这四个问题对应四层能力，层层依赖，任何一层缺失都会让上层变成"看起来很美"的 demo。

## 2. 四层结构

```
┌──────────────────────────────────────────────────────────────────────────┐
│ L4  AUTONOMY   watcher → alerts → report → dashboard                     │
│     增量拉取 · 5 类预警 · 周报 Markdown · 本地看板（6 维度）              │
├──────────────────────────────────────────────────────────────────────────┤
│ L3  MEMORY     SQLite property graph + natural-language query            │
│     Student/Challenge/Submission/Message/QAPair + 8 类边                │
│     8 类查询意图（缺交/学生提交/活跃/FAQ/完成率/画像/风险/状态）           │
├──────────────────────────────────────────────────────────────────────────┤
│ L2  COGNITION  classifier · linker · detector · qa                       │
│     8 类意图 · 挑战归属 · 提交归并与完整性 · 问答配对                     │
├──────────────────────────────────────────────────────────────────────────┤
│ L1  TRANSPORT  bridge（jsonl / chatlog / wechat-cli 三种适配器）          │
│     微信导出 → 统一 JSONL schema（6 种消息类型）                          │
└──────────────────────────────────────────────────────────────────────────┘
                    ▲                                    ▲
              原始导出（本地）                    产物（data/out/*）
```

数据流：

```
messages.jsonl
   │  bridge.load / normalize
   ▼
Message[]  ──classifier──▶  Message[] + intent/confidence
   │                            │
   │                            ├──linker──▶ + challenge_ref
   │                            ├──detector──▶ Submission[] + Claim[]
   │                            └──qa──▶ QAPair[]
   ▼
build_graph() ──▶ graph.db ──▶ QueryEngine.ask("C4 还有谁没交？")
   │
   ├── AlertEngine ──▶ Alert[]
   ├── ReportEngine ──▶ Markdown 周报
   └── dashboard ──▶ http://127.0.0.1:8765
```

**关键设计**：所有前端（CLI / watcher / dashboard / tests）都调用同一个
`pipeline.run()`，返回同一个 `Context`。因此周报里的数字、看板上的数字、
`ask` 回答的数字，三者永远一致——不存在"报表和查询对不上"这种最常见的系统病。

## 3. 层间契约

| 边界 | 契约 | 校验点 |
|---|---|---|
| L1 → L2 | `schemas/message.schema.json` | `Message.validate()`，非法消息在入口报错 |
| L2 → L3 | `Submission` / `QAPair` dataclass | `detector._build()` 与 `qa.extract()` |
| L3 → L4 | `GraphStore` + `Context` | 图节点/边类型白名单，写错类型直接抛错 |
| L4 → 人 | Markdown / JSON / HTTP | `verify.py` 的验收脚本 |

契约是**可执行**的：`python -m wcm.cli verify` 会真的跑一遍并给出 PASS/FAIL。

## 4. 关键决策与取舍

### 4.1 为什么用 SQLite 做 property graph，而不是 Neo4j

| 方案 | 优点 | 为什么没选 |
|---|---|---|
| Neo4j | 原生图查询、Cypher | 要 Docker/JVM；老师的笔记本装不动；一学期一个班只有 10³–10⁴ 节点，图数据库的优势发挥不出来 |
| NetworkX + pickle | 纯 Python、原型快 | 并发写会丢数据；watcher 增量 upsert 需要事务；pickle 不便备份与 diff |
| **SQLite + 邻接表** | 零安装、事务、单文件可拷贝、FTS5 全文检索 | 深链查询要多次 join（本场景最多 3 跳，性能足够） |

代价：遍历语义要在 Python 里实现（`neighbors()`），而不能写 Cypher。
收益：`cp data/graph.db backup.db` 就是完整备份，老师能自己拷走。

### 4.2 为什么分类器是"规则优先 + LLM 兜底"

- 规则：确定性、离线、0 成本、**每条判定可解释**（老师会问"为什么说这是提交"）
- LLM：擅长语义歧义，但延迟高、有成本、结果不稳定，且离线教室不可用
- 组合：规则给出置信度，只有 `<0.55` 的 5–10% 消息升级给 LLM，且 LLM 失败时回退

实测：705 条消息，规则全量 25 ms；如果每条都调 LLM，按 0.8 s/条计需要 ~9 分钟。

### 4.3 为什么"提交"要按 48h 窗口归并

真实行为：学生先发产出，10 分钟后再发 AI 日志，第二天补拿来说明。
如果按单条消息计，会产生 3 个"不完整提交"和 3 条误报。
归并后得到 1 个提交 + 精确的"缺哪一份"——这才是老师能行动的信息。

### 4.4 为什么 watcher 必须幂等

`watcher` 可能因为崩溃、重启、重复调度而多次处理同一批消息。
如果每次 `tick` 都 `INSERT`，图会膨胀、报告会重复、预警会刷屏。
因此：节点 `id` 由 `(type, key)` 决定，边有 `UNIQUE(type, src, dst)`，
全部走 `INSERT ... ON CONFLICT DO UPDATE`。重放同一批消息 → 图不变。

### 4.5 为什么看板用 `http.server`

挑战要求"本地可访问的仪表盘"。任何需要 `npm install` 的方案，在老师机器上的
真实存活率都很低。整页 HTML 内联 CSS/JS、无 CDN、无构建步骤，一个请求加载完毕。

## 5. 失败模式与降级

| 故障 | 行为 | 为什么不选另一种 |
|---|---|---|
| 微信导出工具不可用 | `BridgeError` + 具体启动命令提示，不写半截文件 | 静默产出空文件会让下游以为"本周没人说话" |
| LLM 端点超时 | 计数 3 次后自动停用，回退规则结果 | 重试会拖慢整批处理，且标签不该因网络抖动而变 |
| 单条消息字段缺失 | 立即抛 `SchemaError` 并指出字段 | 猜测字段含义会污染整条链路 |
| 学生群昵称改了 | 记 `unmapped sender` 到日志，不猜 | 猜错会把 A 的提交记到 B 头上，比漏记更糟 |
| checkpoint 损坏 | 回退到"全量重跑"路径（幂等保证正确性） | 直接崩溃不可接受 |
| 磁盘写满 | 写文件用临时文件 + `os.replace`，避免半截 JSON | 原子写是免费的正确性 |

## 6. 扩展点

| 想做的事 | 改哪里 | 不用改哪里 |
|---|---|---|
| 换图数据库 | 重新实现 `GraphStore` 的 8 个方法 | 所有 L2/L4 代码 |
| 换 LLM | `llm.py` 的 `classify()` | 规则引擎与阈值 |
| 新增校内挑战 | `config/challenges.yaml` | 代码 |
| 新增一类预警 | `AlertEngine` 加一个 `_xxx_alerts()` | 报告与看板（自动带出） |
| 新增查询意图 | `QueryEngine._route()` + 一个 `_answer_xxx()` | 前端 |
| 接飞书/钉钉 | 新写一个 `SourceAdapter` | L2 及以上全部 |

## 7. 性能（本机实测，705 条消息 / 20 学生 / 8 挑战）

| 阶段 | 耗时 |
|---|---|
| load | ~15 ms |
| classify | ~25 ms |
| link | ~8 ms |
| detect | ~4 ms |
| qa | ~9 ms |
| graph build | ~280 ms |
| alerts | ~6 ms |
| **合计** | **~350 ms** |

若一个班一学期 5000 条消息，线性外推约 2.5 s，完全在"每周跑一次"的预算内。
图中的 280 ms 主要是 SQLite 事务提交次数；如果消息量再上一个数量级，
把 `commit()` 从"每条一次"改成"每 500 条一次"即可（`graph.py` 已留出接口）。

## 8. 与 KSTAR 的对应

| 层 | KSTAR 环节 | 认知层次 |
|---|---|---|
| L1 | K → S（感知数据） | Perception |
| L2 | S → T（理解意图） | Comprehension |
| L3 | T → A（生成行动） | Application |
| L4 | A → R → K（闭环学习） | Creation |

系统的每一层本身就是一次认知循环的落地；这不是比喻，而是设计约束：
L4 的预警阈值必须能被 L2 的反馈校准（例如"分类器把提交判成闲聊"会体现在
`claimed_no_file` 预警的数量上）。
