# 安装与配置 · SETUP

## 0. 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| Python | 3.10+ | 只用标准库，**无需 pip install** |
| 操作系统 | Windows / macOS / Linux | 已验证 Windows 11 + Python 3.12 |
| 磁盘 | < 50 MB | 代码 + 语料 + 图数据库 |
| 网络 | 不需要 | 只有启用 LLM 兜底时才需要 |

检查：

```bash
python --version    # 期望 3.10 以上
```

## 1. 三步跑通（使用内置回放语料）

```bash
cd wechat-class-manager

# 1) 生成确定性回放语料（705 条消息，20 学生 × 8 挑战）
python data/gen_demo.py

# 2) 跑通 L1–L4，产物写入 data/out/
python -m wcm.cli pipeline

# 3) 自检：24 项验收 + 168 个单元测试
python -m wcm.cli verify
python -m unittest discover -s tests
```

预期最后一行是 `PASS 24/24` 与 `OK`。看板：

```bash
python -m wcm.cli dashboard --port 8765
# 浏览器打开 http://127.0.0.1:8765
```

## 2. 接入真实微信群

> ⚠️ 合规前置：只处理**你自己所在班级**的群，导出前在群里说明用途并取得同意；
> 不要把含个人信息的原始导出提交到任何仓库（`.gitignore` 已拦截 `data/messages_real*.jsonl`）。

### 方案 A：chatlog（Windows / macOS 推荐）

```bash
# 安装（上游提供多种方式，择一）
#   brew install sjzar/tap/chatlog
#   scoop install chatlog
#   或从 GitHub Releases 下载

chatlog server --addr 127.0.0.1:5030        # 启动本地 HTTP API
```

然后让 bridge 走 chatlog 适配器：

```bash
# Windows PowerShell
$env:WCM_SOURCE="chatlog"; $env:WCM_CHATLOG_API="http://127.0.0.1:5030"
python wechat_bridge.py --group "Elite20 AI+X 2026秋季班" --days 7 --output data/messages.jsonl
```

### 方案 B：wechat-cli（Linux / macOS）

```bash
pipx install wechat-cli
wechat-cli init           # 首次解密需要微信已登录
$env:WCM_SOURCE="wechat-cli"
python wechat_bridge.py --group "Elite20 AI+X 2026秋季班" --days 30 --output data/messages.jsonl
```

### 方案 C：已有导出文件（最稳）

任何工具导出的 JSON/JSONL，只要能映射到字段，都可用 `jsonl` 适配器：

```bash
python -m wcm.cli bridge --group "群名" --days 30 --output data/messages.jsonl --source jsonl
```

字段映射见 `wcm/bridge.py::normalize()`，支持 `time/createTime/timestamp`、
`sender/talker/from`、`type/msgType`（数字码 1/3/34/43/47/49/10000 自动折叠）
以及 `<appmsg>` XML 的标题/链接提取。**新增一种导出格式只需改这一个函数。**

## 3. 配置你的班级

### 3.1 名单 `data/students.json`

必须与微信群昵称完全一致（含空格/emoji）。改名后要同步，否则提交会被记为
`unmapped sender`（不会猜，避免记到别人头上）。

```json
{
  "student_id": "S01",
  "wechat_id": "wx_u001",
  "nickname": "李瑞翔",
  "major": "计算机科学与技术",
  "skill_tags": ["Python", "系统设计"],
  "role": "student"
}
```

### 3.2 挑战 `config/challenges.yaml`

```yaml
  - id: C5
    name_cn: GitHub
    due_date: "2026-11-22"
    signal_keywords: [C5, GitHub, repo, 仓库, 开源, commit]
    required_kinds: [产出, AI日志, 拿来说明]   # 完整性基线
```

`required_kinds` 决定"什么算交齐"。改这里就能适配不同课程的交付规范。

### 3.3 路由阈值 `config/group_config.yaml`

```yaml
routing:
  submission_window_hours: 48      # 多次上传归并成一个提交
  question_answer_window_hours: 72 # 问答配对窗口
  silent_days: 7                   # 沉默预警阈值
  deadline_warning_days: 3         # 截止前预警
  activity_drop_ratio: 0.5         # 本周活跃度低于均值 50% 触发
  low_completion_threshold: 0.3    # 完成率低于 30% 触发
```

改完跑 `python -m wcm.cli lint` 校验，再 `python -m wcm.cli verify`。

## 4. 定时运行（可选）

### Windows 任务计划程序

```powershell
$action = New-ScheduledTaskAction -Execute "python" `
  -Argument "-m wcm.cli watch --ticks 1" -WorkingDirectory "D:\path\to\wechat-class-manager"
Register-ScheduledTask -TaskName "wcm-hourly" -Action $action `
  -Trigger (New-ScheduledTaskTrigger -Once -At 8am -RepetitionInterval (New-TimeSpan -Hours 1))
```

### cron（macOS / Linux）

```cron
0 9 * * * cd /opt/wechat-class-manager && python -m wcm.cli watch --ticks 1 >> data/state/cron.log 2>&1
```

### 常驻循环

```bash
python -m wcm.cli watch --interval 3600   # 每小时 tick 一次
```

## 5. 启用 LLM 兜底（可选）

只有 OpenAI 兼容接口（Ollama / vLLM / LM Studio / 云端 API 都行）：

```bash
$env:WCM_LLM_BASE_URL="http://127.0.0.1:11434/v1"
$env:WCM_LLM_API_KEY="sk-..."          # 本地 Ollama 可填任意非空字符串
$env:WCM_LLM_MODEL="qwen2.5:7b-instruct"

python -m wcm.cli classify --use-llm true
```

不配置也能跑：规则引擎的结果是完整的，LLM 只是对低置信度样本的二次判断。

## 6. 接到真实数据之后的 20 分钟（v0.3）

这是本项目最重要的一段：**没有真实数据校准，96.6% 只是一个流水线正确性证明**。

```bash
# ① 脱敏（真实导出绝不提交）
python -m wcm.cli redact --source data/messages_real.jsonl --out-dir data/redacted
#   → data/redacted/{messages,students,teachers}.json(l) 可提交；map.json 不要提交

# ② 抽样 150 条放进 Excel，只填 gold_intent 一列（拿不准就留空）
python -m wcm.cli annotate --sample 150
#   → data/annotation/sample.csv（含填写说明 data/annotation/README.txt）

# ③ 导入 + 校准（输出误差分析与词表建议）
python -m wcm.cli calibrate --import data/annotation/sample.csv \
    --labels data/labels_real.jsonl --output docs/CALIBRATION.md
```

`calibrate` 会给出三样东西，按顺序看：

1. **总体**：真实准确率与宏 F1（这是你唯一可以对外说的数字）；
2. **最常错的 5 组**：如果是「社交↔讨论」这类天然模糊对，接受它，别过拟合；
3. **词表建议**：`把 '交了' 加入 SUBMIT_VERBS（出现 17 次）` —— 这才是一次能提分 5 个点的修改。

改完词表重跑第 ③ 步，**只接受宏 F1 提升的改动**（准确率会被多数类骗）。

## 7. 降级与压测（回答"真实环境会不会崩"）

```bash
python -m wcm.cli stress          # 4 个实验，约 15 秒；结果写 docs/STRESS.md
python -m wcm.cli stress --quick  # 跳过 5k 规模实验
```

四个实验各自回答一个评审会问的问题：

| 实验 | 回答 |
|---|---|
| 命名丢失 35% | 学生把附件叫 `作业final2.zip` 会怎样（答案：识别不出来，这是设计选择） |
| 清空 reply_to | 微信不记录引用回复时问答还能不能抽（答案：能，30→30） |
| +10% 群外噪声 | 广告/英文/表情会不会污染上下文（答案：−0.4%） |
| 规模 ×7（4935 条） | 一学期跑得动吗（答案：457 ms） |

## 8. 让别人独立验收（15 分钟）

```bash
powershell -ExecutionPolicy Bypass -File scripts/verify_all.ps1      # Windows
bash scripts/verify_all.sh             # macOS / Linux
```

按 `docs/ACCEPTANCE.md` 的清单逐项打勾，重点做三个「不能作弊」的检查：
幂等性（连跑两次比图谱）、增量性（重放最后一批应为 0 新增）、脱敏往返（指标不变）。

## 9. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `no message stream at ...` | 还没跑过 bridge | 先 `python data/gen_demo.py` 或 `python -m wcm.cli bridge ...` |
| `chatlog API unreachable` | chatlog 服务没起 | `chatlog server --addr 127.0.0.1:5030` |
| 提交全部显示"未提交" | 文件名不含 `_C5_` | 这是**有意暴露**的真实问题：命名不规范老师就看不见 |
| 中文乱码 | 控制台编码 | `set PYTHONIOENCODING=utf-8`（本工具已强制 stdout 为 utf-8） |
| `database is locked` | 同时跑了两个 watcher | 一个班只跑一个 watcher；SQLite 已开 WAL |
| 学生改名后不匹配 | 名单未更新 | 更新 `data/students.json`（或加 nickname 别名） |
| 看板打不开 | 端口被占 | `--port 8766` |

## 10. 卸载

删目录即可。没有注册表、没有全局包、没有后台服务。
数据全在 `data/`（`graph.db`、`out/`、`state/`），删前可先备份 `data/graph.db`。
