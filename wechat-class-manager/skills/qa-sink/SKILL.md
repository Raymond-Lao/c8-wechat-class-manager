---
name: qa-sink
description: 从群消息中抽取问答对（谁问、谁答、等了多久、质量如何），沉淀为可检索的课程 FAQ。当需要"把群里散落的好问题变成 FAQ"或回答"关于 X 的常见问题有哪些"时使用。
---

# qa-sink（Layer 2：Q&A 沉淀）

## 何时触发

- 同一类问题一周被问三次，需要沉淀
- 新同学入群需要 FAQ 自助
- 需要识别"谁在帮谁"（mentoring 关系）

## 输入 / 输出

输入：已分类的 `Message[]`。
输出：

```json
{
  "qa_id": "qa_0007",
  "question": "C5 的仓库必须 public 吗？",
  "asker_name": "陈思远",
  "answer": "不用，private 也可以，给老师加 collaborator 就行。",
  "answerer_name": "王浩然",
  "topic_tags": ["GitHub", "仓库"],
  "quality_score": 0.82,
  "latency_minutes": 12
}
```

## 配对算法（三信号加权）

| 信号 | 权重 | 说明 |
|---|---|---|
| 线程回复（`reply_to` 指向该问题） | 0.40 | 最强证据 |
| 时间邻近（72h 内，线性衰减） | 0.25 | 中文群常用"接话"而非引用 |
| 内容像回答（非问句 + 长度） | 0.35 | 排除"同一个人补充提问" |

低于 `0.45` 直接丢弃——**错误的 FAQ 比没有 FAQ 更糟**，老师会引用它。

## 质量分构成

`0.35×配对分 + 0.25×响应速度 + 0.25×回答长度 + 0.15×含链接/代码 + 0.15×线程回复`

## 调用

```bash
python -m wcm.cli qa --top 10
python -m wcm.cli ask "关于 GitHub 的常见问题有哪些？"
```

## 输出消费方式

- 直接发群："本周高频问题 Top5"
- 转公众号文章（C7）
- 交给 `class-report` 放进周报第四节
