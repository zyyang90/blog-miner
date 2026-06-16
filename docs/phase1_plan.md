# Phase 1 实现计划：采集、归一化与脱敏

> 面向实现者（AI agent / 开发者）的指导文档。
> 前置阅读：`README.md`（尤其第 5 节数据模型、第 7 节隐私）、`docs/phase0_findings.md`（实测格式）。
> 预计工期：3–4 天。

## 0. 目标与范围

把本机 **Claude Code CLI** 与 **Kimi Code CLI** 的会话文件，采集 → 还原为统一会话模型 → 脱敏 → 落地到 SQLite，并提供命令行入口。**本阶段不做 LLM 萃取、不做博客生成、不做飞书发布**（那是 Phase 2+）。

完成标准一句话：`uv run python -m ai_session_miner collect` 能把最近 N 天的 Claude/Kimi 会话，去重、脱敏后存进本地 SQLite，且**脱敏自检零残留**。

### 范围内

- 两个 Collector（Claude / Kimi）
- 统一数据模型（Pydantic）
- 脱敏模块（正则 + 专有词典 + 反向校验）
- SQLite 存储（已处理记录 + 会话快照）
- CLI 入口 `collect`

### 范围外（不要做）

- LLM 调用 / 知识萃取
- 过滤打分、博客生成、飞书发布
- Qwen / Codex / Cursor 采集器（未来扩展，但接口要给它们留位置）

## 1. 交付物（目标文件树）

```
src/ai_session_miner/
├── __init__.py
├── __main__.py            # CLI 入口：python -m ai_session_miner collect
├── models.py              # Pydantic：Turn / Session
├── anonymizer.py          # 脱敏：正则 + 词典 + 反向校验（安全核心）
├── storage.py             # SQLite：processed_sessions + 会话快照
├── config.py              # 路径、天数、词典文件位置等可配置项
└── collectors/
    ├── __init__.py
    ├── base.py            # 抽象基类 BaseCollector
    ├── claude.py          # ClaudeCollector
    └── kimi.py            # KimiCollector
tests/
├── test_anonymizer.py     # 必须有：脱敏与反向校验
├── test_claude_collector.py
└── test_kimi_collector.py
config/
└── proprietary_terms.txt  # 专有词词典（产品名/代号/客户名），每行一个，可空起步
```

新增依赖：`pydantic>=2`（已有）。SQLite 用标准库 `sqlite3`，不引 ORM。测试用 `pytest`（已在 dev 依赖）。

## 2. 数据模型（`models.py`）

以 README 第 5 节为准，落成可用代码。注意实测细节：

```python
from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel

Role = Literal["user", "assistant", "system", "tool"]

class Turn(BaseModel):
    role: Role
    text: str                      # 脱敏后的纯文本视图，供后续 LLM 阅读
    raw: dict[str, Any]            # 原始记录全量保留（脱敏后）
    timestamp: datetime | None = None
    parent_uuid: str | None = None
    tokens: int | None = None

class Session(BaseModel):
    session_id: str
    tool: Literal["claude", "kimi"]
    project: str                   # 项目标识（Claude: cwd / 编码目录名；Kimi: workDir）
    created_at: datetime
    turns: list[Turn]
    source_path: str               # 原始文件路径，便于追溯
    snapshot_at: datetime          # 本次采集固化时间（对抗 compact）
    events: list[dict] = []        # 非对话事件（已脱敏）：Kimi 的工具调用序列等，见 3.3
```

**关键原则**：`raw` 不丢任何原始字段，但**写入前必须先脱敏**（见第 4 节）。`text` 是从 `raw` 派生的扁平视图。

> **`events` 字段（后补）**：用于保留不进对话主链、但对**技能挖掘（README 第 11 节）**至关重要的事件——主要是 Kimi 的 `context.append_loop_event`（`tool.call`/`tool.result`，含工具名与参数）和 `context.apply_compaction`。Claude 的工具调用已在 `turn.raw` 中，此字段通常为空。必须在采集阶段固化，不能依赖事后重读可能已被 compact 的源文件。`content_hash` 已将 `len(events)` 纳入。

## 3. Collector 设计

### 3.1 抽象基类（`collectors/base.py`）

把「数据源是文件还是数据库」抽象掉，为未来 Codex(SQLite) 留位。

```python
from abc import ABC, abstractmethod
from pathlib import Path
from datetime import datetime
from ..models import Session

class BaseCollector(ABC):
    tool: str                       # "claude" | "kimi"

    @abstractmethod
    def discover(self, since: datetime) -> list[Path]:
        """列出最近 since 之后修改的会话源（文件或其他句柄）。"""

    @abstractmethod
    def parse(self, source: Path) -> Session | None:
        """把单个会话源解析为 Session；无效返回 None。"""

    def collect(self, since: datetime) -> list[Session]:
        out = []
        for src in self.discover(since):
            s = self.parse(src)
            if s and s.turns:
                out.append(s)
        return out
```

`scripts/phase0_explore.py` 里已有可复用的逻辑（`iter_jsonl`、`collect_claude_sessions`、`collect_kimi_sessions`），直接迁移进来，不要重写。

### 3.2 ClaudeCollector（`collectors/claude.py`）

**源**：`~/.claude/projects/<编码目录>/<session-id>.jsonl`，每行一条记录。

**还原算法**：

1. 读全部记录（容错跳过坏行）。
2. 过滤出对话记录：`type in {"user", "assistant"}`（`attachment` 作为补充，见下）。
3. 用 `uuid` / `parentUuid` 建链：以 `parentUuid` 串成主链；忽略 `isSidechain: true` 的子 agent 分支（这些信息仍在 `raw` 里）。
4. 每条对话记录 → 一个 `Turn`：
   - `role` ← `message.role`
   - `timestamp` ← 顶层 `timestamp`（ISO 8601）
   - `parent_uuid` ← `parentUuid`
   - `tokens` ← `message.usage`（若有）
   - `text` ← 由 `message.content` 扁平化得到（见下）

**`message.content` 扁平化（重要，有坑）**：

- ⚠️ **`content` 可能是 `str`，也可能是 `list`**。实测 user 消息常为纯字符串；assistant 多为 block 数组。两种都要处理。
- 当为 `list`：按 block `type` 处理——
  - `text` → 取 `text`
  - `thinking` → 可选纳入（标注来源），`signature` 字段丢弃
  - `tool_use` → 渲染为 `「调用工具 {name}: {input 摘要}」`
  - `tool_result` → 渲染为 `「工具结果: {content 摘要}」`，注意 `content` 也可能是数组
  - `image` → 占位 `「[图片]」`，**绝不**把 base64 放进 text
- 拼接为可读文本。

**元数据**：`project` ← 顶层 `cwd`（取不到则用编码目录名解码）；`created_at` ← 首条对话记录的 `timestamp`。

### 3.3 KimiCollector（`collectors/kimi.py`）

**源**：`~/.kimi-code/sessions/<workDirKey>/session_<sessionId>/agents/main/wire.jsonl`。
可用 `~/.kimi-code/session_index.jsonl`（`sessionId`/`sessionDir`/`workDir`）做**辅助校验**，但**权威来源是扫目录**（索引未来可能移除）。

**还原算法**（Kimi 是事件流，比 Claude 复杂）：

1. 读全部事件。
2. 主对话来自 `type == "context.append_message"`，结构：

   ```json
   {
     "type": "context.append_message",
     "time": 1781574503901,
     "message": {
       "role": "user|assistant",
       "content": [{ "type": "text", "text": "..." }],
       "toolCalls": [],
       "origin": { "kind": "user" }
     }
   }
   ```

   - `role` ← `message.role`
   - `text` ← `message.content` 数组扁平化（规则同 Claude 的 list 分支）
   - `timestamp` ← 顶层 `time`（**毫秒** epoch，需 `datetime.fromtimestamp(time/1000)`）
   - `toolCalls` 非空时并入 text 摘要

3. `context.append_loop_event` 含 agent 循环细节（`step.begin/end`、`tool.call`/`tool.result`、`thinking`、`content.part`）。主链对话以 `append_message` 为准；**但 loop_event 必须保留进 `Session.events`**——它是技能挖掘（README 第 11 节）的核心原料（工具名 + 参数 + 顺序）。顶层结构为 `{"type":"context.append_loop_event","event":{...},"time":...}`，整条记录存入 `events`。
   > ⚠️ 历史教训：早期版本在此处 `continue` 丢弃了 loop_event，导致 Kimi 的工具调用序列完全丢失。因 Phase 1 的立身之本是「固化快照对抗 compact」，不能留到后续阶段再去重读可能已被 compact 的源文件——必须在采集时就固化。
4. `context.apply_compaction`（含 `summary`/`tokensBefore`/`tokensAfter`）一并存入 `events`，既是长会话被压缩的证据，也供技能挖掘参考。
5. 元数据：`session_id` ← 目录名 `session_<uuid>`；`project` ← `workDir`（从 `state.json` 或 index 取）；`created_at` ← `metadata` 事件或首条 `append_message` 时间。

**注意**：`events` 同样要走脱敏 + `assert_clean`（其 `args` 里有路径、可能含专有词）。

## 4. 脱敏模块（`anonymizer.py`）——安全核心，最高优先级

Phase 0 的脱敏已验证有效（邮箱/域名/key/IP/base64 图片都清零），把它**提炼为可复用、可测试的模块**，并补两层 Phase 0 缺的能力。

### 4.1 三层脱敏

**第一层：正则规则**（迁移自 `scripts/phase0_explore.py`，已验证）

- `sk-...` → `<API_KEY>`
- 邮箱 → `<EMAIL>`
- IPv4 → `<IP>`
- 公司/内网域名 → `<INTERNAL_DOMAIN>`
- `password=/secret=...` → `<SECRET>`
- 长 token（收敛过的规则，**勿用裸 `[a-zA-Z0-9]{32,}`**，会误伤 SHA/base64/UUID）
- 键名命中（`api_key`/`token`/`secret`/`authorization`/`signature`…）→ 值替换 `<REDACTED>`
- base64 `image` block → 整块替换 `<IMAGE>`

  ⚠️ **已知待修 false positive**：当前内网域名正则的后缀分支（`internal|corp|local|lan|private|svc...`）允许裸词匹配，导致 `local-command-caveat` 里的 `local` 被误脱敏成 `<INTERNAL_DOMAIN>`。修正：要求这些后缀前必须有 `域名.` 前缀（即去掉前缀组的 `*` 可选性，或显式要求至少一个 `xxx.` 段），公司主域名 `taosdata.com`/`tdengine.com` 保持现有写法。

**第二层：专有词词典**（Phase 0 缺，本阶段新增）

- 从 `config/proprietary_terms.txt` 读入产品名 / 内部代号 / 客户名（如 `taos-xservice`、`pspace-repair`），逐行一个，大小写不敏感，整词精确替换为 `<TERM>` 或分类占位。
- 词典可空起步，但模块和加载逻辑必须就位，便于随时补词。
- 这是正则永远抓不到的那类敏感词的唯一防线。

**第三层：反向校验**（Phase 0 缺，本阶段新增，**硬性**）

- 提供 `assert_clean(text_or_obj) -> None`：脱敏后用一组「绝不应出现」的模式 grep 自检——邮箱、`taosdata.com`/`tdengine.com`、词典词、`sk-` 等。
- 命中即 `raise SensitiveDataLeak(...)`，让采集流程**显式失败**，而不是默默写入。
- 这条是上一轮事故（「跑了脱敏 ≠ 已脱敏」）的根因防护，不可省。

### 4.2 接口

```python
def desensitize_value(value: Any) -> Any: ...   # 递归脱敏 dict/list/str
def desensitize_text(text: str) -> str: ...
def assert_clean(value: Any) -> None: ...        # 反向校验，残留则 raise
class SensitiveDataLeak(Exception): ...
```

调用约定：Collector 产出 `Session` 后，对 `raw` 与 `text` 统一 `desensitize_value`，再 `assert_clean`，最后才交给 storage 落库。**顺序不可颠倒**。

## 5. 存储（`storage.py`）

SQLite，标准库即可。`*.sqlite` 已在 `.gitignore`，默认落在 `data/`（也已 gitignore）。

两张表（最小）：

```sql
CREATE TABLE IF NOT EXISTS processed_sessions (
    tool TEXT NOT NULL,
    session_id TEXT NOT NULL,
    source_path TEXT,
    content_hash TEXT,            -- 内容指纹，源文件变化可重采
    first_seen TEXT,
    last_seen TEXT,
    turn_count INTEGER,
    PRIMARY KEY (tool, session_id)
);

CREATE TABLE IF NOT EXISTS session_snapshots (
    tool TEXT NOT NULL,
    session_id TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,   -- 脱敏后的 Session.model_dump_json()
    PRIMARY KEY (tool, session_id, snapshot_at)
);
```

去重逻辑：`(tool, session_id)` 已存在且 `content_hash` 未变 → 跳过；变了（会话又长了 / 即将被 compact）→ 追加一条新 snapshot（对抗 compact 的核心）。

## 6. CLI（`__main__.py`）

```
uv run python -m ai_session_miner collect [--days N] [--tool claude|kimi|all] [--dry-run]
```

- `--days`：回溯天数，默认 7。
- `--dry-run`：只解析+脱敏+打印统计，不写库（方便验证脱敏）。
- 输出：每个工具发现/新增/跳过的会话数，脱敏校验是否通过。
- 不引重型 CLI 框架，标准库 `argparse` 即可。

## 7. 测试要求（`tests/`）

**`test_anonymizer.py`（必须，重点）**：

- 构造含邮箱 / `taosdata.com` / `sk-xxx` / IP / 词典词 / base64 image block 的样本，断言脱敏后全部清零。
- 断言 `assert_clean` 对残留样本会 `raise`。
- 回归用例：`local-command-caveat` 中的 `local` **不应**被误脱敏（验证 4.1 的 false-positive 修复）。

**Collector 测试**：用 `samples/` 里已脱敏的真实样本作 fixture（注意它们已脱敏，仅用于验证解析结构，不用于验证脱敏）；断言 str/list 两种 content 都能解析、时间戳正确、turns 非空。

## 8. 验收标准（Definition of Done）

- [ ] `uv run python -m ai_session_miner collect --days 7` 跑通，Claude + Kimi 都能采到会话。
- [ ] 二次运行同一会话被正确去重；会话变长后能追加新 snapshot。
- [ ] 落库前所有内容经过三层脱敏 + `assert_clean`，**自检零残留**。
- [ ] Claude `content` 为 `str` 与 `list` 两种形态都能解析。
- [ ] Kimi 毫秒时间戳正确换算；`append_message` 主链还原正确。
- [ ] `pytest` 全绿，脱敏测试覆盖第 7 节列出的用例。
- [ ] `raw` 全量保留（脱敏后），未做有损丢弃。
- [ ] 不引入 LLM / 网络调用。

## 9. 实现者须知（实测踩坑清单）

1. **Claude `message.content` 可能是字符串**，不是只有数组——别假设。
2. **Kimi 时间是毫秒 epoch**（顶层 `time`），Claude 是 ISO 8601（顶层 `timestamp`），别混。
3. **base64 图片绝不进 text/库**，统一 `<IMAGE>` 占位，否则体积爆炸 + 脏数据（Phase 0 曾把一张 PNG 切成 145 个 token 碎片）。
4. **内网域名正则会误伤裸词** `local`/`lan` 等，按 4.1 修。
5. **专有词典 + 反向校验是这阶段相对 Phase 0 的真正增量**，不是可选润色——它们是「送出仓库的数据」的安全底线。
6. **复用 `scripts/phase0_explore.py`** 的发现/读取/脱敏逻辑，不要从零重写。
7. **不要把原始会话写进仓库**；`data/`、`*.sqlite`、`samples/` 均已 gitignore，保持现状。
