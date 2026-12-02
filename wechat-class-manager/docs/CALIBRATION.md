# 分类器校准报告 · CALIBRATION

> 生成时间：2026-12-02T18:51:58+08:00 ｜ 标注样本：**705** 条
> 标注来源：人工标注（sample.csv 导入）

## 总体

- 准确率：**96.6%**（多数类基线 45.2%）
- 宏平均 F1：**0.941**

## 每类指标

| intent | precision | recall | F1 | support |
|---|---|---|---|---|
| announcement | 1.00 | 0.90 | 0.95 | 10 |
| answer | 0.96 | 0.87 | 0.91 | 78 |
| discussion | 0.54 | 0.96 | 0.69 | 26 |
| question | 1.00 | 1.00 | 1.00 | 34 |
| resource | 1.00 | 1.00 | 1.00 | 13 |
| social | 1.00 | 0.95 | 0.97 | 222 |
| submission | 1.00 | 1.00 | 1.00 | 319 |
| system | 1.00 | 1.00 | 1.00 | 3 |

## 最常错的 5 组

| 金标 | 被判成 | 次数 |
|---|---|---|
| 回答 | 讨论 | 10 |
| 闲聊 | 讨论 | 10 |
| 闲聊 | 回答 | 2 |
| 通知 | 讨论 | 1 |
| 讨论 | 回答 | 1 |

## 误判样本

**answer->discussion**
- 我理解是 字数不设下限，但内容要能被别人复现，如果不确定可以 @助教-小林 确认一下。
- 建议先看一遍 翻译 的评分细则，里面写了权重，比猜靠谱。
- 我理解是 C8 需要 proposal + demo + AI日志 + 拿来说明 + AAR，如果不确定可以 @助教-小林 确认一下。

**social->discussion**
- 第一次用 Figma，还挺好玩
- 第一次用 Figma，还挺好玩
- 第一次用 Figma，还挺好玩

**social->answer**
- 第一次用 Figma，还挺好玩
- 有人知道二教 302 的网怎么连吗

**announcement->discussion**
- 群文件里放了《挑战总览》和《提交规范 v2》，先看完再提问，能省大家很多时间。

**discussion->answer**
- 有个问题一直没想明白：到底要不要给每个学生建独立画像，会不会过度设计。

## 词表建议（改一行就能提分）

| 目标意图 | 建议 token | 出现次数 | 建议 |
|---|---|---|---|
| 闲聊 | 挺好 | 7 | 考虑把 '挺好' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 还挺 | 7 | 考虑把 '还挺' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 一次 | 7 | 考虑把 '一次' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 第一 | 7 | 考虑把 '第一' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 次用 | 7 | 考虑把 '次用' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | figma | 7 | 考虑把 'figma' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 有人 | 5 | 考虑把 '有人' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 的网 | 5 | 考虑把 '的网' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 人知 | 5 | 考虑把 '人知' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 道二 | 5 | 考虑把 '道二' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 二教 | 5 | 考虑把 '二教' 加入 wcm/classifier.py 的 SOCIAL_CUES |
| 闲聊 | 知道 | 5 | 考虑把 '知道' 加入 wcm/classifier.py 的 SOCIAL_CUES |

## 怎么用这份报告

1. 先看「最常错的 5 组」：如果是社交↔讨论这类天然模糊对，接受它，别过拟合；
2. 再看「词表建议」：真正能提分的是这一类（一个词影响几十条）；
3. 每次改完词表重跑 `python -m wcm.cli calibrate`，只接受**宏 F1 提升**的改动。
