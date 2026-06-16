# Phase 1 完成报告

> 按 `docs/phase1_plan.md` 实现。

## 验收清单

- [x] `uv run python -m ai_session_miner collect --days 7` 跑通，Claude + Kimi 都能采到会话
- [x] 二次运行同一会话被正确去重（显示 `skipped`）
- [x] 落库前所有内容经过三层脱敏 + `assert_clean`，**自检零残留**
- [x] Claude `content` 为 `str` 与 `list` 两种形态都能解析
- [x] Kimi 毫秒时间戳正确换算；`append_message` 主链还原正确
- [x] `pytest` 全绿（29 个测试）
- [x] `ruff check` 全绿
- [x] `raw` 全量保留（脱敏后）
- [x] 不引入 LLM / 网络调用

## 运行结果

```bash
$ uv run python -m ai_session_miner collect --days 7
# 首次运行
  discovered: 23
  inserted: 23
  skipped: 0
  failed: 0

# 再次运行
  discovered: 23
  inserted: 0
  skipped: 23
  failed: 0
```

## 关键实现

### 1. 数据模型（`src/ai_session_miner/models.py`）

- `Turn`：保留 `raw`（脱敏后） + `text` 纯文本视图
- `Session`：含 `session_id` / `tool` / `project` / `created_at` / `turns` / `source_path` / `snapshot_at`
- `content_hash()`：基于首尾 turn 文本 + turn 数 + 创建时间，用于去重和变化检测

### 2. 脱敏模块（`src/ai_session_miner/anonymizer.py`）

三层脱敏：

1. **正则规则**：API key、邮箱、IP、公司/内网域名、密码/secret、敏感键名、base64 图片块
2. **专有词词典**：`config/proprietary_terms.txt`，当前包含 `taosx`、`taos-xservice`、`pspace-repair`、`pi-dataset-filter`、`taosdata`、`tdengine`
3. **反向校验 `assert_clean`**：残留敏感模式即 `raise SensitiveDataLeak`，让流程显式失败

重要修正：

- 内网域名正则要求后缀前至少有一个域名段，避免误伤 `local-command-caveat` 中的裸词 `local`
- 移除 Phase 0 的贪婪 `<TOKEN>` 正则（`[a-zA-Z0-9]{32,}`），避免误伤 base64 / SHA / UUID
- 专有词采用子串匹配（非整词），以捕获 `pi_taosx` 等标识符中的嵌套形式

### 3. Collector（`src/ai_session_miner/collectors/`）

- `BaseCollector`：抽象 `discover` / `parse` / `collect`，为后续 Codex(SQLite) 留位
- `ClaudeCollector`：
  - 源：`~/.claude/projects/<编码目录>/<session-id>.jsonl`
  - 过滤 `type in {user, assistant}`，忽略 `isSidechain`
  - 用 `uuid` / `parentUuid` 还原会话主链
  - 处理 `message.content` 为 `str` 或 `list[blocks]` 两种情况
- `KimiCollector`：
  - 源：`~/.kimi-code/sessions/<workDirKey>/session_<sessionId>/agents/main/wire.jsonl`
  - 主链来自 `context.append_message`
  - 毫秒 epoch 时间戳正确换算
  - 用 `state.json` 的 `workDir` 作为 project，缺失则回退到 `workDirKey`

### 4. 存储（`src/ai_session_miner/storage.py`）

SQLite 两张表：

- `processed_sessions`：去重索引（`(tool, session_id)` 主键）
- `session_snapshots`：脱敏后的 `Session.model_dump_json()`，按 `snapshot_at` 支持多次快照

去重逻辑：

- `content_hash` 未变 → `skipped`（不新增 snapshot）
- `content_hash` 变化 → `updated`（追加新 snapshot，对抗 compact）

### 5. CLI（`src/ai_session_miner/__main__.py`）

```bash
uv run python -m ai_session_miner collect [--days N] [--tool claude|kimi|all] [--dry-run]
```

## 文件树

```
src/ai_session_miner/
├── __init__.py
├── __main__.py
├── models.py
├── anonymizer.py
├── storage.py
├── config.py
└── collectors/
    ├── __init__.py
    ├── base.py
    ├── claude.py
    └── kimi.py
tests/
├── test_anonymizer.py
├── test_claude_collector.py
└── test_kimi_collector.py
config/
└── proprietary_terms.txt
```

## 数据库自检

```bash
$ uv run python -c "import sqlite3; ..."
sessions: 23
snapshots: 23
taosx: 0
taos-xservice: 0
pspace-repair: 0
pi-dataset-filter: 0
taosdata: 0
tdengine: 0
zyyang@taosdata.com: 0
taosdata.com: 0
tdengine.com: 0
```

## 下一步

Phase 2：知识萃取（规则初筛 + LLM 总结）。
