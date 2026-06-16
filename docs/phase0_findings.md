# Phase 0 格式探查报告

> 执行时间：2026-06-16
> 脚本：`scripts/phase0_explore.py`

## 1. 执行摘要

- 发现 **Claude Code CLI** 最近 7 天主会话文件：16 个
- 发现 **Kimi Code CLI** 最近 7 天主会话文件：9 个
- 所有示例已脱敏并保存到 `samples/`
- 关键发现：两种 CLI 的 `.jsonl` 都不是线性消息列表，而是带 `parentUuid` / `uuid` 的异构事件流；Kimi 的 `session_index.jsonl` 在当前版本仍存在，可作为交叉验证。

## 2. 文件路径（实测）

| 工具 | 主会话路径 | 备注 |
|------|------------|------|
| Claude | `~/.claude/projects/<encoded-project-path>/<session-id>.jsonl` | 项目路径被编码为 `-Users-yangzy-Projects-tsdb` 这种形式；子 agent 放在 `<session>/subagents/agent-*.jsonl` |
| Kimi | `~/.kimi-code/sessions/<workDirKey>/session_<sessionId>/agents/main/wire.jsonl` | `state.json` 在同目录下，含会话标题 `title` |
| Kimi 索引 | `~/.kimi-code/session_index.jsonl` | 当前版本**仍然存在**，含 `sessionId` / `sessionDir` / `workDir` |

## 3. Claude 格式详情

### 3.1 顶层记录结构

每条记录是一个 JSON 对象，常见 `type`：

- `mode` / `permission-mode`：会话元数据，重复出现
- `file-history-snapshot`：文件备份快照
- `user`：用户输入
- `assistant`：模型回复
- `attachment`：用户粘贴/附件
- `system`：系统事件（含 `subtype: compact`，即上下文压缩）
- `last-prompt`：最后提示文本
- `queue-operation`：操作队列事件（少量）

### 3.2 核心字段

```python
{
    "type": "user" | "assistant" | "attachment" | "system" | ...,
    "uuid": "...",
    "parentUuid": "...",
    "sessionId": "...",
    "timestamp": "2026-06-16T01:47:43.791Z",
    "cwd": "/Users/yangzy/workspace/ai-session-miner",
    "entrypoint": "claude",
    "gitBranch": "main",
    "isSidechain": false,
    "message": {...},          # user/assistant 实际内容
    "userType": "user" | "assistant",
    "version": "1.0",
    # assistant 特有
    "attributionMcpServer": "...",
    "attributionMcpTool": "...",
    "slug": "...",
    # system 特有
    "subtype": "compact" | "meta" | ...,
    "content": {...},
    "messageCount": N,
    "durationMs": N,
    "level": "INFO" | ...,
}
```

### 3.3 `message` 内容结构

`message` 是嵌套对象：

```json
{
  "role": "assistant",
  "model": "claude-opus-4-8",
  "content": [
    {"type": "thinking", "thinking": "...", "signature": "..."},
    {"type": "text", "text": "..."},
    {"type": "tool_use", "name": "Read", "input": {...}},
    {"type": "tool_result", "content": [...], "is_error": false}
  ]
}
```

关键类型：

| content block type | 含义 |
|--------------------|------|
| `text` | 模型自然语言输出 |
| `thinking` | 模型思考过程（含签名，需脱敏/截断） |
| `tool_use` | 工具调用请求 |
| `tool_result` | 工具执行结果 |

### 3.4 上下文压缩

长会话会出现 `type: system, subtype: compact` 记录，代表早期内容被 compact 成摘要。这正是「每日固化快照」要对抗的问题。

## 4. Kimi 格式详情

### 4.1 顶层记录结构

Kimi 的 `wire.jsonl` 是一个事件流，常见 `type`：

- `metadata`：协议版本、创建时间、app 版本
- `config.update`：配置更新（含 `systemPrompt`、`modelAlias`、`thinkingLevel`）
- `tools.set_active_tools`：可用工具列表
- `permission.set_mode`：权限模式
- `turn.prompt`：用户输入
- `context.append_message`：追加到上下文的完整消息
- `context.append_loop_event`：agent 循环中的步骤/工具事件（数量最多）
- `context.apply_compaction`：上下文压缩事件
- `usage.record`：token 使用记录
- `permission.record_approval_result`：工具调用审批结果
- `tools.update_store`：工具存储更新
- `turn.cancel`：取消 turn

### 4.2 核心字段

```python
{
    "type": "context.append_message",
    "time": 1781574503901,      # 毫秒时间戳
    "message": {
        "role": "user" | "assistant",
        "content": [{"type": "text", "text": "..."}],
        "toolCalls": [],
        "origin": {"kind": "user"}
    }
}
```

### 4.3 事件类型详解

`context.append_loop_event` 数量最多，常见 `event.type`：

- `step.begin` / `step.end`：agent 步骤
- `tool.invoke` / `tool.result`：工具调用与结果
- `thinking`：思考过程
- `message`：模型生成的消息片段

`context.apply_compaction` 包含 `summary`、`tokensBefore`、`tokensAfter`、`compactedCount`，和 Claude 的 compact 对应。

### 4.4 与 session_index.jsonl 的关系

`~/.kimi-code/session_index.jsonl` 当前版本**仍然存在**，每行记录：

```json
{"sessionId":"session_...","sessionDir":"...","workDir":"..."}
```

可用作路径解析的辅助源，但不应作为唯一来源（README 已据此修正）。

## 5. 脱敏策略（已落地）

`scripts/phase0_explore.py` 中实现了 Phase 0 级别的脱敏。注意：**该脱敏仅用于生成本地 `samples/`，`samples/` 已加入 `.gitignore` 不会提交**；更严格的脱敏将在 Phase 1 的 `anonymizer` 模块中实现。

1. 键名敏感字段直接替换为 `<REDACTED>`：`api_key`、`token`、`secret`、`password`、`signature`、`authorization` 等
2. 正则匹配：
   - `sk-...` API key → `<API_KEY>`
   - 邮箱地址 → `<EMAIL>`
   - IPv4 地址 → `<IP>`
   - 公司域名（`taosdata.com`、`tdengine.com`）及内网域名后缀 → `<INTERNAL_DOMAIN>`
   - `password=...` / `secret=...` → `<SECRET>`
3. base64 图片块整体替换为 `{"type": "image", "source": "<IMAGE>"}`，避免破坏样本且减少体积
4. 示例中对超长字符串进行截断（2000 字符），避免 sample 文件过大

> Phase 0 验证：重新生成 samples 后，`grep` 未再发现邮箱、公司域名、长 base64 字符串残留。

## 6. 对 Phase 1 采集器的设计启示

1. **不要假设消息列表是平铺的**：Claude 的 `user` / `assistant` / `attachment` / `system` 通过 `parentUuid` 构成树；Kimi 的真实对话需要从 `context.append_message` 和 `context.append_loop_event` 中重建。
2. **保留原始记录**：两种格式未来都会变，且 Kimi 事件流高度异构。归一化后的 `Turn` 只作为视图，`raw` 必须保留。
3. **每日固化快照必要**：两种 CLI 都有 compaction 事件，说明长会话会被压缩。
4. **Kimi 的 session_index.jsonl 是辅助而非权威**：实现 Collector 时应优先扫描 `sessions/` 目录，同时可用索引做校验。
5. **内容块异构**：Claude 的 `message.content` 是数组，元素可能是 `text` / `thinking` / `tool_use` / `tool_result`；Kimi 的 `message.content` 也是数组，但事件细节在 `context.append_loop_event` 中。

## 7. 下一步：Phase 1 计划

按 README 的 Phase 1，接下来需要：

1. 在 `src/ai_session_miner/collectors/` 下实现 `ClaudeCollector` 与 `KimiCollector`
2. 定义 `Turn` / `Session` Pydantic 模型（参考 README 第 5 节）
3. 实现基于 `parentUuid` 的会话主链重建（Claude）和基于 `context.append_message` 的消息重建（Kimi）
4. 把脱敏规则抽象为可配置模块 `src/ai_session_miner/anonymizer.py`
5. 引入 SQLite 记录 `processed_sessions`，避免重复处理
6. 命令行入口：`uv run python -m ai_session_miner collect`
