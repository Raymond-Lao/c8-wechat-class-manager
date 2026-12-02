# C8 提交包 · 李瑞翔

> **项目**：微信群 → 班级管理 Agent Skill（WeChat Group as Class Management Agent Skill）
> **方向**：Project C（课程生产体系）的交付层
> **提交日期**：2026-12-02
> **状态**：可运行、可验收（24/24）、可复现

---

## 一、文件清单

### 申请阶段（4 件套）

| 文件 | 说明 |
|---|---|
| [`李瑞翔_C8_proposal.md`](李瑞翔_C8_proposal.md) | 项目申请书（5 部分：选择 / 拿来主义 / KSTAR 执行方案 / 角色 / 早期验证） |
| [`李瑞翔_C8_demo.md`](李瑞翔_C8_demo.md) | 早期验证物：3 条命令复现全部结论 |
| [`李瑞翔_C8_AI日志.md`](李瑞翔_C8_AI日志.md) | Proposal 与实现过程的 AI 协作记录（11 轮 + 3 次翻车 + 3 条原则） |
| [`李瑞翔_C8_拿来说明.md`](李瑞翔_C8_拿来说明.md) | 9 个参考来源的检索→判断→重构台账 |

### 执行阶段（W1 / W2）

| 文件 | 说明 |
|---|---|
| [`李瑞翔_C8_W1_产出说明.md`](李瑞翔_C8_W1_产出说明.md) | 迭代 1 交付物（L1 数据 + L2 理解） |
| [`李瑞翔_C8_AAR_W1.md`](李瑞翔_C8_AAR_W1.md) | 迭代 1 复盘（R̂ vs R、ΔR、3 个失败分析） |
| [`李瑞翔_C8_W1_AI日志.md`](李瑞翔_C8_W1_AI日志.md) | 迭代 1 的 AI 使用记录 |
| [`李瑞翔_C8_W1_拿来更新.md`](李瑞翔_C8_W1_拿来更新.md) | 迭代 1 新评估的 5 个来源 |
| [`李瑞翔_C8_W2_产出说明.md`](李瑞翔_C8_W2_产出说明.md) | 迭代 2 交付物（L3 记忆 + L4 闭环 + 验收） |
| [`李瑞翔_C8_AAR_W2.md`](李瑞翔_C8_AAR_W2.md) | 迭代 2 复盘（4 个失败分析，含 2 次幂等性定位） |
| [`李瑞翔_C8_W2_AI日志.md`](李瑞翔_C8_W2_AI日志.md) | 迭代 2 的 AI 使用记录（重点记 AI 出错处） |
| [`李瑞翔_C8_W2_拿来更新.md`](李瑞翔_C8_W2_拿来更新.md) | 迭代 2 新评估的 5 个来源 + 对 W1 决定的二次评估 |

### 系统本体（可运行）

| 路径 | 说明 |
|---|---|
| [`wechat-class-manager/`](wechat-class-manager/) | 完整系统（纯标准库，168 个测试，24 项验收） |
| [`wechat-class-manager/README.md`](wechat-class-manager/README.md) | 项目总览 / 快速开始 / 已知局限 |
| [`wechat-class-manager/docs/VERIFICATION.md`](wechat-class-manager/docs/VERIFICATION.md) | **验收记录（24 项自动生成）** |
| [`wechat-class-manager/docs/ACCEPTANCE.md`](wechat-class-manager/docs/ACCEPTANCE.md) | **独立验收单**（给别人签字：7 步一键 + 3 个不能作弊的检查） |
| [`wechat-class-manager/docs/STRESS.md`](wechat-class-manager/docs/STRESS.md) | 降级与规模实测（命名丢失/无引用/噪声/×7） |
| [`wechat-class-manager/docs/CALIBRATION.md`](wechat-class-manager/docs/CALIBRATION.md) | 分类器校准报告（误差分析 + 词表建议） |
| [`wechat-class-manager/docs/dashboard_snapshot.html`](wechat-class-manager/docs/dashboard_snapshot.html) | 离线看板快照（双击即开） |
| [`wechat-class-manager/docs/DEMO_QUERIES.md`](wechat-class-manager/docs/DEMO_QUERIES.md) | 8 个查询的真实输出 |
| [`wechat-class-manager/ARCHITECTURE.md`](wechat-class-manager/ARCHITECTURE.md) | 架构、决策、取舍、失败模式 |

---

## 二、按时间读（建议）

| 你有多少时间 | 读什么 |
|---|---|
| **3 分钟** | 本文件 + 打开 `docs/dashboard_snapshot.html` |
| **10 分钟** | `李瑞翔_C8_proposal.md` 第 2 节（拿来主义）+ `docs/VERIFICATION.md` 总览表 |
| **30 分钟** | 上面 + `README.md` + `ARCHITECTURE.md` 第 4 节（关键决策） |
| **要复现** | 见下方「三、复现」 |

---

## 三、复现（约 60 秒）

```bash
cd wechat-class-manager
powershell -ExecutionPolicy Bypass -File scripts/verify_all.ps1     # 一键 7 步（Windows）；macOS/Linux 用 scripts/verify_all.sh
```

或手动逐步：

```bash
python data/gen_demo.py        # 705 条回放语料（确定性，逐字节可复现）
python -m wcm.cli pipeline     # L1–L4 全链路，产物写 data/out/
python -m wcm.cli verify       # 24 项验收 + 168 个测试 → docs/VERIFICATION.md
python -m wcm.cli stress       # 降级/规模实测 → docs/STRESS.md
```

预期结尾：`✅ PASS  24/24 checks` 与 `OK`（168 tests）。

看板：

```bash
python -m wcm.cli dashboard --port 8765        # → http://127.0.0.1:8765
```

---

## 四、对应评分维度（自查）

| 维度 | 权重 | 我拿什么证明 |
|---|---|---|
| **交付质量** | 25 | 705 条消息 → 96 提交 / 30 问答 / 859 节点 / 45 预警 / 周报 / 看板；24 项验收全过；`docs/VERIFICATION.md` 可复现 |
| **问题解决** | 20 | 三个真实痛点各有对应机制：缺交清单（归并+完整性）、命名不规范（显式暴露而非猜）、问答淹没（三信号配对+主题重叠）；每处都有失败→修正记录 |
| **产物完整性** | 15 | README/SETUP/ARCHITECTURE/LICENSE/CHANGELOG/schemas/config/skills/tests/docs 齐全；零依赖可运行；离线看板快照 |
| **AI 使用质量** | 20 | 3 份 AI 日志（proposal + W1 + W2）：11 轮记录、7 次驳回、3 次 AI 判断出错、prompt 三版对比、可追溯到具体模块 |
| **复盘质量** | 20 | 2 份 AAR：R̂/R/ΔR 量化、7 个失败分析（含 2 次幂等性定位）、意外发现、下周计划与阈值调整；每周一条「发现更好的方案」 |

---

## 五、诚实声明（请连同结论一起看）

1. **数据是脱敏回放语料**（`data/gen_demo.py` 确定性生成），不含任何真实聊天记录；
2. **96.6% 是 in-distribution 结果**，证明流水线正确，不证明任意真实班级的准确率；
3. **未做微信写回**（自动催交/自动回复）：合规与封号风险，v1 明确不做；
4. **未在真实微信导出上验证**：适配器有单元测试，但缺真实数据校准。
   为此提供了三件工具，把这件事从「口号」变成「20 分钟」：
   `redact`（脱敏成可提交语料）→ `annotate --sample 150`（Excel 填一列）→ `calibrate`（误差分析 + 词表建议）；
   并且已经证明**脱敏往返后提交数 96→96、完整 91→91、姓名泄漏 0**（见 `docs/STRESS.md`、`docs/VERIFICATION.md` L4-7）。

一个不敢写边界的交付物，通常也没想清楚边界。以上四点都写进了 AAR 的「没完成什么」。

---

## 六、提交前自检（给未来的我）

- [x] 选定了具体项目并说明理由（C + 具体落地形态）
- [x] 拿来主义 ≥3 个来源（实际 9 个），每个有 adopted/removed/improved
- [x] 列了「评估后不采用」的方案及原因（wetrace / Neo4j / Wechaty / jieba / embedding）
- [x] KSTAR 五段齐全，R̂ 可量化
- [x] 角色与边界清晰（Architect + Builder，5 条不做什么）
- [x] 有早期验证物（可运行系统 + 24 项验收）
- [x] AI 日志完整（含失败与驳回）
- [x] 拿来说明可追溯到具体文件
- [x] 每周有可验证产出（W1/W2 各 8–10 件）
- [x] AAR 有 ΔR、失败分析、下周计划、每周一条「更好方案」
- [x] 所有数字可用命令复现（`verify`）
