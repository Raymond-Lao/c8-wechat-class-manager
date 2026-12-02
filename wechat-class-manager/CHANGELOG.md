# CHANGELOG

## v0.3 — 2026-12-02（可被他人使用：manifest / 校准 / 压测 / 脱敏 / 独立验收）

**新增**
- `wcm/registry.py` + `skills/*/skill.json` + `schemas/skill.schema.json`：
  Skill 从「文档」变成「可注册 manifest」（name/module/entrypoint/triggers/boundaries 全部校验）
- `wcm/annotate.py`：抽样标注（CSV，Excel 可填）→ 导入 → 真实数据校准 + **词表建议**
  （不只知道 85%，还告诉你该往哪个词表加哪个词）
- `wcm/stress.py`：四个降级实验（命名丢失 / 无引用回复 / 10% 群外噪声 / ×7 规模），
  每个都对真实管线做输入变异后测量，结论由测量结果生成而非预设
- `wcm/redact.py`：一致假名 + PII 清洗，输出可提交语料（`map.json` 单独且 git-ignored）
- `scripts/verify_all.ps1` / `.sh` + `docs/ACCEPTANCE.md`：
  一键验收 + 给**别人**签字的独立验收单（含 3 个不能作弊的检查与抽样核对表）
- CLI：`annotate` / `calibrate` / `stress` / `redact` / `skills --json|--validate|--route`
- `WCM_STUDENTS` / `WCM_TEACHERS`：让脱敏语料自带假名名单与角色

**修复**
- `classifier` 里硬编码的教师昵称（`{"王老师","助教-小林"}`）会让脱敏语料丢失全部角色 →
  改为只信 roster（`msg.is_from_teacher`）
- `Config.group` 支持 `WCM_STUDENTS` 覆盖，脱敏语料不必改提交里的配置文件

**验收**
- 24/24 项通过（新增：manifest 校验、降级实测、脱敏往返）
- 测试 168 个（新增 16 个：registry / annotate / stress / redact）

## v0.2 — 2026-12-02（闭环 + 验收）

**新增**
- `wcm/graph.py`：SQLite property graph（7 类节点 / 8 类边），upsert 幂等
- `wcm/query.py`：8 类自然语言查询意图
- `wcm/watcher.py`：增量监控 + checkpoint + 崩溃后不丢消息
- `wcm/alerts.py`：6 条预警规则
- `wcm/report.py`：周报/月报 Markdown + JSON 快照
- `wcm/dashboard.py`：本地看板（6 维度）+ 静态 HTML 快照导出
- `wcm/verify.py`：24 项验收脚本，生成 `docs/VERIFICATION.md`
- `skills/`：6 个子 Skill + 1 个伞状 Skill
- `docs/`：数据说明、查询演示、预警规则、等级映射

**修复**
- 图谱重建后边数不一致：SQLite WAL 残留文件导致旧数据"复活"，改为删除 `-wal`/`-shm` 并清表
- 风险名单过宽（20 人里 18 人上榜）：改为只统计**已逾期**，临近截止交给 `deadline_soon`
- 未见过的学生显示"999 天未发言"：改为"从未在群里发言"
- 看板平均覆盖率把未开始的挑战算进去：改为只统计已开始挑战
- QA 配对被无关消息污染：加入主题词重叠惩罚（overlap < 0.10 扣 0.20）

## v0.1 — 2026-12-01（数据 + 理解）

**新增**
- `wcm/bridge.py`：jsonl / chatlog / wechat-cli 三种适配器 + 字段归一化
- `wcm/schema.py`：消息/提交/问答/预警数据类与校验
- `wcm/classifier.py`：8 类意图规则分类器 + 评估（准确率/宏 F1/混淆矩阵）
- `wcm/linker.py`：挑战关联（文件名 → 显式 → 关键词 → 上下文继承）
- `wcm/detector.py`：提交归并 + 完整性清单 + 提交矩阵
- `wcm/qa.py`：问答配对与质量评分
- `data/gen_demo.py`：确定性回放语料（705 条 / 20 学生 / 8 挑战）
- `config/`、`schemas/`、`tests/`（168 个用例）

**已知问题（v0.2 已修）**
- 图谱重建幂等性未验证
- 问答配对的语义相关性靠阈值硬扛
- 风险规则把"未开始"和"落后"混为一谈
