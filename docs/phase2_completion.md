# Phase 2 完成报告：知识萃取

> 按 `docs/phase2_plan.md` 实现。

## 验收清单

- [x] `uv run python -m ai_session_miner extract --dry-run` 跑通，能打印候选与得分
- [x] 真实 `extract` 链路完整：初筛 → 缓存 → 脱敏自检 → 分段 → LLM → 笔记入库
- [x] 缓存幂等：`content_hash` 未变时不重复调用 LLM（单元测试覆盖）
- [x] 长会话走 map-reduce 分段，不切单条 turn（单元测试覆盖）
- [x] 脱敏自检拦截含公司域名的会话，未进入 LLM（单元测试覆盖）
- [x] 只发送 `turn.text`，绝不发送 `turn.raw` 或 `events`
- [x] `export` 支持 Markdown / JSON，`--min-score` 过滤生效
- [x] LLM 通道可配置：`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`
- [x] `.env.example`、`notes/` gitignore 就位
- [x] `pytest` 全绿：52 passed
- [x] `ruff check` 全绿

## 运行结果

### dry-run（初筛 + 成本预估，不联网）

```bash
$ uv run python -m ai_session_miner extract --days 7 --dry-run
=== summary ===
  total: 26
  prefilter_rejected: 4
  cache_hit: 0
  blocked: 0
  llm_calls: 0
  failed: 0
  extracted: 0

  dry-run candidates: 22
```

### export（基于手动插入的 demo note 验证）

```bash
$ uv run python -m ai_session_miner export --out notes/test.md --format md
Exported 1 notes to notes/test.md
$ uv run python -m ai_session_miner export --out notes/test.json --format json
Exported 1 notes to notes/test.json
```

### 真实 extract（需 LLM_API_KEY）

当前环境未配置 `LLM_API_KEY`，运行会给出明确提示：

```bash
$ uv run python -m ai_session_miner extract --days 7 --limit 1
  [llm-failed] ...: LLM_API_KEY not set. ...
```

配置示例见 `.env.example`。

## 关键实现

### 1. 数据模型（`models.py`）

新增 `ExtractedNote`：

- `topic` / `problem` / `key_insights` / `key_code` / `pitfalls`
- `blog_worthiness` 1–5
- `tags` 供 Phase 3 聚合
- `content_hash` 对应来源快照指纹，用于增量缓存
- `prefilter_score` 便于回溯调参

### 2. 规则初筛（`extractor/prefilter.py`）

- 无 LLM，纯本地规则
- 信号：turn 数、长度、代码/diff、报错关键词、解决信号、琐碎惩罚
- 输出 `score` / `reasons` / `is_candidate`
- `--dry-run` 只跑初筛，用于阈值校准和成本预估

### 3. LLM 客户端（`extractor/llm.py`）

- OpenAI 兼容 SDK，云端/本地通用
- 配置走环境变量：`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` / `LLM_MAX_TOKENS`
- JSON 容错解析：直接解析 → ` ```json ` 代码块 → 首个 `{...}` 块
- 重试机制 + 失败不阻塞整体
- 无 API key 时给出明确提示

### 4. 分段（`extractor/chunker.py`）

- token 估算：`len(text) // 4`
- 整段 ≤ budget：single-shot
- 超预算：map-reduce，按 turn 边界切分，不切单条 turn
- 单条 turn 超大时单独成段

### 5. 萃取编排（`extractor/extract.py`）

省钱三关：

1. 初筛淘汰
2. `content_hash` 缓存命中淘汰
3. 仅候选分段送 LLM

防御性自检：送 LLM 前对 `turn.text` 再跑一次 `assert_clean`，残留即 `blocked`。

### 6. 存储（`storage.py`）

新增 `extracted_notes` 表，主键 `(tool, session_id, content_hash)`。

新增方法：

- `iter_latest_sessions()`：每个会话取最新快照
- `get_cached_note()`：缓存命中检查
- `save_note()`：写入/覆盖笔记
- `iter_notes(min_worthiness)`：供 export 与 Phase 3

### 7. 导出（`exporter.py`）

- Markdown：人类可读，含标题、元信息、分节
- JSON：结构化全量，供后续聚合
- 支持 `--min-score` 和 `--tool` 过滤

### 8. CLI（`__main__.py`）

```bash
uv run python -m ai_session_miner collect ...
uv run python -m ai_session_miner extract [--days N] [--min-score S] [--limit N] [--model M] [--force] [--dry-run]
uv run python -m ai_session_miner export [--out PATH] [--format md|json] [--min-score S] [--tool T]
```

## 文件树

```
src/ai_session_miner/
├── extractor/
│   ├── __init__.py
│   ├── prefilter.py
│   ├── llm.py
│   ├── chunker.py
│   ├── prompts.py
│   └── extract.py
├── exporter.py
├── models.py
├── storage.py
├── config.py
├── anonymizer.py
├── collectors/
└── __main__.py
tests/
├── test_prefilter.py
├── test_chunker.py
├── test_extract.py
├── test_exporter.py
├── test_anonymizer.py
├── test_claude_collector.py
└── test_kimi_collector.py
```

## 修复的回归

在重写 `__main__.py` 时，曾漏掉 `session.events` 的脱敏，导致重新 collect 时 Kimi 会话因工具结果中的敏感信息泄漏。已修复：`_desensitize_session` 恢复对 `events` 的递归脱敏。

## 测试

```bash
$ uv run pytest tests/ -v
52 passed

$ uv run ruff check src/ tests/ scripts/
All checks passed!
```

## 下一步

Phase 3：按周聚合与博客成文。
