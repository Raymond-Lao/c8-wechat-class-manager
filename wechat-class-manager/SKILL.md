   
name: wechat class manager
description: 把微信群变成可查询、可追踪、可行动的班级管理系统（提交追踪、考勤/活跃度、Q&A 沉淀、学生画像、周报预警）。当用户提到微信群、班级管理、提交统计、谁没交、群消息分析、班主任助手时使用。
   

# WeChat Class Manager（总入口 Skill）

## 这个 Skill 解决什么问题

微信群是中国大学课程管理的事实标准，但它只是消息流。本 Skill 在消息流上加一层
Agent 智能层：把「谁交了什么 / 谁在问什么 / 谁掉队了」变成结构化、可查询、可行动的数据。

三层结构：

| Layer | 模块 | 职责 |
|   |   |   |
| L1 Transport | `wcm.bridge` | 微信导出 → 标准化 JSONL 消息流 |
| L2 Cognitive | `wcm.classifier` / `linker` / `detector` / `qa` | 意图分类、挑战关联、提交检测、Q&A 抽取 |
| L3 Memory | `wcm.graph` / `query` | Property Graph 存储 + 自然语言查询 |
| L4 Autonomy | `wcm.watcher` / `alerts` / `report` / `dashboard` | 增量监控、预警、周报、看板 |

## 触发场景

  「这周班级状态如何？」「C4 还有谁没交？」「张三提交了哪些挑战？」
  「最近一周谁最活跃？」「关于 GitHub 的常见问题有哪些？」
  需要每周自动生成班级周报、需要给掉队学生预警
  需要把群里散落的问答沉淀成课程 FAQ

## 快速调用

```bash
python  m wcm.cli pipeline                 # 跑通 L1–L4，产物写入 data/out/
python  m wcm.cli ask "C4 还有谁没交？"      # 自然语言查询
python  m wcm.cli report   days 7          # 生成周报 Markdown
python  m wcm.cli dashboard   port 8765    # 本地看板
python  m wcm.cli watch   ticks 1          # 增量监控一次
```

## 输入 / 输出契约

  输入：`data/messages.jsonl`（schema 见 `schemas/message.schema.json`），或
  `WCM_SOURCE=chatlog|wechat cli` 指定的本地导出器。
  输出：`data/out/{messages_normalized.jsonl, submissions.json, qa_pairs.json,
  alerts.json, summary.json, graph_export.json, report_YYYY MM DD.md}`。
  记忆：`data/graph.db`（SQLite property graph，可整库拷贝/备份）。

## 组合方式

本 Skill 是伞状入口，子 Skill 可单独被 Agent 调用：

  `wechat bridge` — 只取数据
  `msg classifier` — 只打意图标签
  `submission tracker` — 只做提交矩阵与完整性
  `qa sink` — 只沉淀问答
  `student profile` — 只看某个学生
  `class report` — 只出周报

## 边界（不做什么）

  不替代微信，不自动给所有人发消息（写回需要 Wechaty，属可选高阶项，默认关闭）
  不做成绩评定，不替代老师判断；只提供可核查的事实与建议
  不上传任何数据到云端；默认全本地运行
