---
name: msg-classifier
description: 给每条群消息打意图标签（submission/question/answer/discussion/announcement/resource/social/system）与挑战归属（C1–C8），规则优先、LLM 兜底。当需要"理解群里每条消息是什么意图"时使用。
---

# msg-classifier（Layer 2：分类与信号提取）

## 何时触发

- 需要把消息流按意图过滤（例如只看提问，或只看通知）
- 需要知道某条消息在讨论哪个挑战
- 需要评估分类器在标注集上的准确率

## 输入

`Message[]`（来自 `wechat-bridge`），以及 `config/challenges.yaml` 里的 `signal_keywords`。

## 输出

每条消息新增三个字段：

```json
{"intent": "question", "confidence": 0.78, "classifier": "rules", "challenge_ref": "C5"}
```

## 判定策略（规则优先）

| 意图 | 主要信号 |
|---|---|
| submission | 附件名匹配 `姓名_C编号_类型`；正文含"提交/交了/上传/查收"且出现 `C\d` |
| question | 问号、`请问/怎么/为什么/能不能`、句末"吗/呢" |
| answer | 有上文未答问题且非同人；句首出现"可以/是的/建议/我记得/我理解"；老师短确认 |
| announcement | 老师/助教 + `通知/公告/提醒/截止/接龙/加油站` 或 `@所有人` |
| resource | 含 http(s) 链接、《》书名、`模板/手册/教程` |
| discussion | 长度 ≥15 且含观点词（`我觉得/其实/所以/权衡`），无问号 |
| social | 短句、寒暄、表情、"收到/哈哈/晚安" |
| system | 微信系统提示（撤回、入群、禁言） |

歧义处理：规则置信度 < 0.55 且配置了 `WCM_LLM_API_KEY` → 调 LLM 兜底；否则保留规则结果。

## 调用

```bash
python -m wcm.cli classify                 # 打印准确率/宏 F1/混淆矩阵
python -m wcm.cli classify --use-llm true  # 打开 LLM 兜底
```

## 质量门槛

- 准确率 > 70%（挑战验收线）
- 宏 F1 ≥ 0.60（自设，防止多数类淹没少数类）
- `submission` 召回 ≥ 0.90（漏判提交对老师代价最高）

## 已知弱点（诚实记录）

1. 社交型问句（"有人拼单奶茶吗"）与提问边界模糊；
2. 讨论首句与回答难分（都发生在问题之后）；
3. 依赖中文关键词，英文/方言群需扩充词表。

改进方向见 `docs/AAR` 与 AAR 报告中的"下周计划"。
