# 验收记录 · VERIFICATION

> 生成时间：2026-12-02T19:15:12+08:00 ｜ Python 3.12.13 ｜ 结果：**24/24 项通过**

本文件由 `python -m wcm.cli verify` 自动生成，所有数字均可复现。
每一项对应 CHALLENGE《C8 WeChat Class Management Challenge》的验收标准。

## 总览

| ID | Level | 验收项 | 期望 | 实际 | 结果 |
|---|---|---|---|---|---|
| L1-1 | Bronze | 从群数据提取 ≥100 条消息 | >=100 | 705 条 | ✅ |
| L1-2 | Bronze | 输出符合 JSON schema | 0 validation errors | 0 errors | ✅ |
| L1-3 | Bronze | 能区分文本/文件/图片等消息类型 | >=3 types | 6 types: file, image, link, system, text, voice | ✅ |
| L1-4 | Bronze | CLI 可重复运行并支持时间范围参数 | 两次 7 天结果一致，35 天窗口更大 | 7d=116 / 7d(repeat)=116 / 35d=562 | ✅ |
| L2-1 | Silver | 分类器准确率 > 70%（标注测试集） | >0.70 | 96.6% (majority baseline 45.2%) | ✅ |
| L2-2 | Silver | 宏平均 F1 ≥ 0.60（自设：防止少数类被多数类淹没） | >=0.60 | 0.941 | ✅ |
| L2-3 | Silver | 正确检测 ≥5 个提交事件 | >=5 | 96 个提交事件（完整 91） | ✅ |
| L2-4 | Silver | 提取 ≥10 个有意义的 Q&A 对 | >=10 | 30 对（平均质量 0.80） | ✅ |
| L2-5 | Silver | 各模块可独立运行，也可 pipeline 组合 | classifier/detector/qa 均可单独调用 | classifier=60 msgs, detector=96 subs, qa=30 pairs | ✅ |
| L3-1 | Gold | Property Graph 存储 ≥20 学生 × 8 挑战 | >=20 students, >=8 challenges | 20 students, 8 challenges, 859 nodes / 1463 edges | ✅ |
| L3-2 | Gold | 自然语言查询覆盖 ≥5 种问题类型 | >=5 distinct intents | 8 intents (active, completion, faq, missing, profile, risk, status, student_submissions) | ✅ |
| L3-3 | Gold | 至少 3 个可演示的查询场景返回结构化数据 | >=3 with data | 8 个返回 data | ✅ |
| L3-4 | Gold | 每个 Skill 遵循标准 SKILL.md 格式（可被 Agent 识别） | >=6 SKILL.md with name/description frontmatter | 6 skills, frontmatter ok=True | ✅ |
| L3-5 | Gold | 代码有测试且测试通过 | 0 failures/errors | 168 tests, 0 failures, 0 errors in 10377 ms | ✅ |
| L3-6 | Gold | Skill 有可执行 manifest（不是只有 SKILL.md 散文） | >=6 manifests, 0 validation problems | 6 manifests, 0 problems | ✅ |
| L4-1 | Platinum | Watcher 增量处理新消息且不重复处理 | tick1>0, tick2>0, tick3=0 | tick1=665, tick2=40, tick3=0 | ✅ |
| L4-2 | Platinum | Alert 能在模拟场景中正确触发 ≥3 种预警 | >=3 types | 4 types: activity_drop, claimed_no_file, overdue, silent_student (45 alerts) | ✅ |
| L4-3 | Platinum | 自动生成结构完整的周报 | >=6 sections incl. KPI/completion/QA/alerts | 6 sections, 158 table cells | ✅ |
| L4-4 | Platinum | Dashboard 展示 ≥5 个维度的班级数据 | >=5 dimensions with data | 6 dimensions: summary, challenges, activity, alerts, matrix, qa | ✅ |
| L4-5 | Platinum | 图谱可重建且幂等（同一输入 → 同一图） | identical node/edge counts | 859/1463 vs 859/1463 | ✅ |
| L4-6 | Platinum | 降级场景有实测（命名丢失 / 无引用 / 噪声） | >=3 experiments with measured delta | 3 experiments, 3 with delta: A. 附件命名不规范=29, B. 没有引用回复=30, C. 10% 群外噪声=0.9617 | ✅ |
| L4-7 | Platinum | 脱敏后指标不变且无原始姓名泄漏（隐私-可用性） | same submission counts, 0 leaked names | submissions 96→96, complete 91→91, leaked=0 | ✅ |
| A-1 | Docs | 交付物齐全（README/安装/架构/数据说明/验收单/许可） | all present | 11/11 | ✅ |
| A-2 | Docs | 代码规模与测试规模可核查 | >=1500 LOC src, >=300 LOC tests | 5515 src / 1212 test LOC | ✅ |

## 证据链

### L1-1 从群数据提取 ≥100 条消息
- 期望：>=100
- 实际：705 条
- 证据：`python data/gen_demo.py` 生成回放语料；`python -m wcm.cli bridge --group ...` 可重复提取

### L1-2 输出符合 JSON schema
- 期望：0 validation errors
- 实际：0 errors
- 证据：所有消息通过 Message.validate()

### L1-3 能区分文本/文件/图片等消息类型
- 期望：>=3 types
- 实际：6 types: file, image, link, system, text, voice
- 证据：{"system": 3, "text": 418, "file": 263, "link": 13, "image": 6, "voice": 2}

### L1-4 CLI 可重复运行并支持时间范围参数
- 期望：两次 7 天结果一致，35 天窗口更大
- 实际：7d=116 / 7d(repeat)=116 / 35d=562
- 证据：`bridge --days 7` 与 `--days 35` 对比，输出写入 data/tmp/

### L2-1 分类器准确率 > 70%（标注测试集）
- 期望：>0.70
- 实际：96.6% (majority baseline 45.2%)
- 证据：macro-F1=0.941，混淆矩阵见 docs/VERIFICATION.md 附表

### L2-2 宏平均 F1 ≥ 0.60（自设：防止少数类被多数类淹没）
- 期望：>=0.60
- 实际：0.941
- 证据：per-class 指标见附表

### L2-3 正确检测 ≥5 个提交事件
- 期望：>=5
- 实际：96 个提交事件（完整 91）
- 证据：按 (学生, 挑战) 在 48h 窗口内归并文件消息，并与 required_kinds 比对完整性

### L2-4 提取 ≥10 个有意义的 Q&A 对
- 期望：>=10
- 实际：30 对（平均质量 0.80）
- 证据：问答配对分数阈值 0.45，低于阈值宁缺毋滥

### L2-5 各模块可独立运行，也可 pipeline 组合
- 期望：classifier/detector/qa 均可单独调用
- 实际：classifier=60 msgs, detector=96 subs, qa=30 pairs
- 证据：见 tests/test_layer2.py::test_modules_run_standalone

### L3-1 Property Graph 存储 ≥20 学生 × 8 挑战
- 期望：>=20 students, >=8 challenges
- 实际：20 students, 8 challenges, 859 nodes / 1463 edges
- 证据：nodes={"Challenge": 8, "Message": 705, "QAPair": 30, "Student": 20, "Submission": 96}

### L3-2 自然语言查询覆盖 ≥5 种问题类型
- 期望：>=5 distinct intents
- 实际：8 intents (active, completion, faq, missing, profile, risk, status, student_submissions)
- 证据：8 个演示问题全部命中，见 docs/DEMO_QUERIES.md

### L3-3 至少 3 个可演示的查询场景返回结构化数据
- 期望：>=3 with data
- 实际：8 个返回 data
- 证据：`python -m wcm.cli demo`

### L3-4 每个 Skill 遵循标准 SKILL.md 格式（可被 Agent 识别）
- 期望：>=6 SKILL.md with name/description frontmatter
- 实际：6 skills, frontmatter ok=True
- 证据：class-report, msg-classifier, qa-sink, student-profile, submission-tracker, wechat-bridge

### L3-5 代码有测试且测试通过
- 期望：0 failures/errors
- 实际：168 tests, 0 failures, 0 errors in 10377 ms
- 证据：`python -m unittest discover -s tests`

### L3-6 Skill 有可执行 manifest（不是只有 SKILL.md 散文）
- 期望：>=6 manifests, 0 validation problems
- 实际：6 manifests, 0 problems
- 证据：name/module/python/triggers/boundaries 全部通过校验

### L4-1 Watcher 增量处理新消息且不重复处理
- 期望：tick1>0, tick2>0, tick3=0
- 实际：tick1=665, tick2=40, tick3=0
- 证据：checkpoint 记录 last_timestamp + seen_ids；重放同一批消息不产生新节点

### L4-2 Alert 能在模拟场景中正确触发 ≥3 种预警
- 期望：>=3 types
- 实际：4 types: activity_drop, claimed_no_file, overdue, silent_student (45 alerts)
- 证据：见 docs/ALERTS.md 的触发条件与样本

### L4-3 自动生成结构完整的周报
- 期望：>=6 sections incl. KPI/completion/QA/alerts
- 实际：6 sections, 158 table cells
- 证据：`python -m wcm.cli report`

### L4-4 Dashboard 展示 ≥5 个维度的班级数据
- 期望：>=5 dimensions with data
- 实际：6 dimensions: summary, challenges, activity, alerts, matrix, qa
- 证据：`python -m wcm.cli dashboard --port 8765` → http://127.0.0.1:8765

### L4-5 图谱可重建且幂等（同一输入 → 同一图）
- 期望：identical node/edge counts
- 实际：859/1463 vs 859/1463
- 证据：upsert 语义 + 唯一索引 (type, src, dst)

### L4-6 降级场景有实测（命名丢失 / 无引用 / 噪声）
- 期望：>=3 experiments with measured delta
- 实际：3 experiments, 3 with delta: A. 附件命名不规范=29, B. 没有引用回复=30, C. 10% 群外噪声=0.9617
- 证据：`python -m wcm.cli stress` → docs/STRESS.md

### L4-7 脱敏后指标不变且无原始姓名泄漏（隐私-可用性）
- 期望：same submission counts, 0 leaked names
- 实际：submissions 96→96, complete 91→91, leaked=0
- 证据：`python -m wcm.cli redact` + `WCM_STUDENTS/WCM_TEACHERS` 指向脱敏名单

### A-1 交付物齐全（README/安装/架构/数据说明/验收单/许可）
- 期望：all present
- 实际：11/11
- 证据：全部齐全

### A-2 代码规模与测试规模可核查
- 期望：>=1500 LOC src, >=300 LOC tests
- 实际：5515 src / 1212 test LOC
- 证据：wc -l 等价统计（跳过空行与注释）

## 附：分类器 per-class 指标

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

## 附：混淆矩阵（行=金标，列=预测）

| gold \ pred | announcement | answer | discussion | question | resource | social | submission | system |
|---|---|---|---|---|---|---|---|---|
| announcement | 9 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| answer | 0 | 68 | 10 | 0 | 0 | 0 | 0 | 0 |
| discussion | 0 | 1 | 25 | 0 | 0 | 0 | 0 | 0 |
| question | 0 | 0 | 0 | 34 | 0 | 0 | 0 | 0 |
| resource | 0 | 0 | 0 | 0 | 13 | 0 | 0 | 0 |
| social | 0 | 2 | 10 | 0 | 0 | 210 | 0 | 0 |
| submission | 0 | 0 | 0 | 0 | 0 | 0 | 319 | 0 |
| system | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 |

## 附：流水线耗时（本机）

| 阶段 | 毫秒 |
|---|---|
| load | 14.9 |
| classify | 23.9 |
| link | 8.0 |
| detect | 3.5 |
| qa | 17.0 |
| graph | 324.5 |
| alerts | 7.0 |
| **合计** | **398.6** |

---

复现命令：

```bash
python data/gen_demo.py            # 生成回放语料（确定性）
python -m wcm.cli pipeline         # 跑通 L1–L4 并落盘所有产物
python -m wcm.cli verify           # 生成本文件
python -m unittest discover -s tests -v
```
