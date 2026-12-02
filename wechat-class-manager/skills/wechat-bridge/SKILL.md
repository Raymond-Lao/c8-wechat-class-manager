---
name: wechat-bridge
description: 从本地微信数据（JSONL 导出 / chatlog HTTP API / wechat-cli）提取指定群在时间窗口内的消息，标准化为统一 JSONL schema。当需要"把群消息拿出来给 Agent 看"时使用。
---

# wechat-bridge（Layer 1：数据桥接）

## 何时触发

- 需要采集某个微信群最近 N 天的消息
- 上游换了导出工具（chatlog → wechat-cli → 自写脚本），但下游不想改
- 需要校验一条消息是否符合 schema

## 输入

| 参数 | 说明 | 默认 |
|---|---|---|
| `group` | 群名称或 chatroom id | 必填 |
| `days` | 回溯天数 | 7 |
| `output` | JSONL 输出路径 | `data/messages.jsonl` |
| `source` | `jsonl` / `chatlog` / `wechat-cli` | 配置或 `WCM_SOURCE` |

## 输出

```json
{
  "msg_id": "m00001",
  "timestamp": "2026-10-19T08:30:37+08:00",
  "sender": {"wechat_id": "wx_u001", "nickname": "李瑞翔"},
  "type": "text|image|file|voice|link|system",
  "content": "消息文本",
  "media_ref": "群文件/李瑞翔/李瑞翔_C5_产出.md",
  "reply_to": "m00012"
}
```

## 调用

```bash
python wechat_bridge.py --group "Elite20 AI+X 2026秋季班" --days 7 --output data/messages.jsonl
python -m wcm.cli bridge --group Elite20 --days 30 --source chatlog
```

## 适配器选择

| 平台 | 推荐 | 原因 |
|---|---|---|
| Windows / macOS | `chatlog` HTTP API | 本地 127.0.0.1，无需搬数据库文件 |
| Linux / macOS | `wechat-cli` | CLI-first，JSON 直出 |
| 任意 | `jsonl`（默认） | 已导出的文件，最稳定，也是测试路径 |

## 失败行为

- 源不可用 → 抛 `BridgeError` 并提示启动命令，**不产出半截文件**
- 单条消息字段缺失 → `SchemaError` 指出具体字段
- 重复 `msg_id` → 去重保留首条，按时间排序

## 契约

`wcm/schemas/message.schema.json`。修改 schema 必须同步 `wcm/schema.py` 与 `tests/test_schema.py`。
