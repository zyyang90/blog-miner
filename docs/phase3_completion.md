# Phase 3 完成报告：博客生成（Composer）

> 按 `docs/phase3_plan.md` 实现。过程中为复用本机 Claude 订阅，扩展了 LLM 双后端；并修复了"LLM 输出未脱敏"的真实缺陷。

## 验收清单（对应 `phase3_plan.md` 第 12 节 DoD）

- [x] `compose --list` 列出候选主题（评分 / 来源 / tags / 来源日期）
- [x] 交互选题可用；`--topic` / `--note` 非交互直选可用
- [x] 生成的草稿为**单主题**，结构 前言 / 正文 / 总结 / 参考，第一人称实事求是
- [x] 内容导向过滤生效：手册 / 功能 / 规章型素材被排除（排除词可配）
- [x] 送 LLM 前 `assert_clean`；含敏感内容的素材被拦截、不产草稿
- [x] 只用 `turn.text`，无 `raw` / `events` 外泄
- [x] `drafts/` 已 gitignore
- [x] `pytest` 全绿且**不联网**（mock LLM）；`ruff` clean
- [x] 端到端真跑：用 **Claude Code 后端**产出真实博客草稿

## 运行结果（真实，Claude Code 后端，零 API key）

前置：`collect --days 30` 增量采集后 DB 共 139 个会话；`extract --days 30 --limit 20` 经 Claude 后端产出 21 条结构化笔记。

```bash
$ uv run ai-session-miner compose --list
[1] (3/5) PI System 中 snapshot 与归档/乱序数据的实时同步原理与连接器实现要点  kimi/session_  2026-07-20  #PI System ...
[2] (3/5) Explorer Activity 推送丢失排查：WebSocket 链路定位与多方案修复       kimi/session_  2026-07-18  #WebSocket #Rust ...
[3] (3/5) 同一条错误消息流入多个持久化路径时的 UTF-8 安全限长：...截断坑        kimi/session_  2026-07-21  #UTF-8 截断 ...
[4] (3/5) Apple Silicon 本地连接 Oracle 报 DPI-1047：...                       kimi/session_  2026-06-29  #Oracle ...
[5] (3/5) Windows 上编译 Rust 项目时遇到的内部 Git 仓库不可达与 tokio ...      kimi/session_  2026-06-29  #Rust ...
[6] (3/5) 在 Cargo.toml 中用 Git 仓库 + 指定 commit 替换缺失或内部的 crate ... kimi/session_  2026-06-26  #Rust #Cargo ...

$ uv run ai-session-miner compose --topic "UTF-8"
已选定：...UTF-8 安全限长...（kimi/session_，3/5）
已生成草稿：drafts/同一条错误消息...UTF-8-安全限长....md
```

产出的草稿：单主题（多路径列宽不一致的 UTF-8 截断坑），结构为 前言 → 多角度分析（两条边界 / 统一截断的坑 / "最坏翻倍"误判 / 预算算法 / 状态与原因不一致）→ 总结（5 点收获 + 待探索），第一人称（"我最开始的本能是…但错得很有代表性"），含 Rust / SQL / C 宏代码块，末尾带来源脚注。脱敏生效（`TDengine` → `<TERM>`）。可直接进人工润色。

## 关键实现

### 1. composer 包（`src/ai_session_miner/composer/`）

- `candidates.py`：`BlogCandidate(note, score, reasons)`。评分门槛过滤（`blog_worthiness >= min_score`）+ **内容导向过滤**（命中排除词如 `用户手册/功能介绍/规章/release note/changelog` 排除；命中"为什么/权衡/对比/踩坑/原理"等优先），按 `blog_worthiness` 降序、`prefilter_score` 兜底。
- `select.py`：交互选题（编号列表，兼容非 TTY 安全退出）；`--note`（session_id 精确）、`--topic`（主题/标签模糊）非交互直选；`--list` 只列。
- `prompts.py`：成文 prompt，落实 README 第 12 节（单主题、第一人称、实事求是、不写成手册、不编造、不搬运，输出 Markdown 正文）。
- `compose.py`：编排 = 组装素材 → **`assert_clean`** → `LLMClient.complete_text()` 成文 → **对输出再脱敏 + `assert_clean`** → Jinja2 落盘 `drafts/<slug>.md`（含 frontmatter 与来源脚注）。LLM 返回空正文抛错、不产空草稿。

### 2. LLM 双后端（超出原 plan，为复用本机 Claude 订阅）

`extractor/llm.py` 重构，把"调用模型"下沉为可替换后端：

- `LLMBackend` 协议：`invoke(prompt, system, temperature) -> str`（返回原始文本）。
- `OpenAIBackend`：原有 OpenAI 兼容逻辑。
- **`ClaudeCodeBackend`**：`claude -p` 子进程，从 stdin 喂 prompt，`--output-format text`，`--allowedTools ""` **禁用工具避免副作用**，复用本机 Claude 登录态，**无需 API key**。
- `LLMClient`：`complete()->dict` 签名**保持不变**（extract 与既有测试无损），新增 `complete_text()->str`（成文用）。`LLM_BACKEND=auto`：有 `LLM_API_KEY` 用 openai，否则有 `claude` CLI 用 claude-code。

> 动机：环境无任何 LLM key，但本机 Claude CLI 已登录。`claude -p` 实测可用，遂把它作为零成本后端。代价是消耗订阅额度且单次较慢，故坚持"先初筛/选题，只把候选送 LLM"。

### 3. 输出脱敏修复（过程中发现的真实缺陷）

原 Phase 2 只对送 LLM 的**输入**做脱敏自检，没对 LLM 的**输出**做。实测发现：即便输入已脱敏成 `<TERM>`，LLM 仍会从上下文脑补还原出 `TDengine` 写进笔记，导致 compose 的 `assert_clean` 拦截、无法成文。

修复（两处，各加一个测试覆盖）：

- `extract`：`_finalize_note()` 对 LLM 返回的笔记文本字段先 `desensitize_text` 再 `assert_clean`，残留即 `SensitiveDataLeak`（计入 blocked）。存库笔记永远干净。
- `compose`：对成文正文 `body` 同样 `desensitize_text` + `assert_clean` 后才落盘，草稿不泄漏。

### 4. storage 扩展

`Storage.get_latest_session(tool, session_id)`：取指定会话最新快照，供 `compose --with-session`（附会话 `turn.text`）与候选来源日期使用。不改既有方法。

### 5. CLI

```bash
uv run ai-session-miner compose [--min-score S] [--tool claude|kimi|all]
                                [--list] [--topic KW | --note SESSION_ID]
                                [--with-session] [--out-dir drafts/]
```

### 6. 配置

`config.py`：`llm_backend`、`claude_binary`、`compose_min_score`（默认 3）、`drafts_dir`、`compose_exclude_terms`。`.env.example` 补 `LLM_BACKEND=auto` 与 Claude Code 后端用法。

## 文件树（Phase 3 新增 / 改动）

```
src/ai_session_miner/
├── composer/                  # 新增
│   ├── __init__.py
│   ├── candidates.py
│   ├── select.py
│   ├── compose.py
│   └── prompts.py
├── extractor/llm.py           # 重构：双后端 + complete_text
├── extractor/extract.py       # _finalize_note 输出脱敏
├── storage.py                 # + get_latest_session
├── config.py                  # + LLM_BACKEND / compose 配置
└── __main__.py                # + compose 子命令
tests/
├── test_candidates.py         # 新增
├── test_compose.py            # 新增（含输出脱敏测试）
├── test_extract.py            # + 输出脱敏测试
└── test_llm.py                # + 后端选择 / complete_text 测试
```

依赖新增 `jinja2>=3`。

## 修复的回归

1. **数据库孤立**：项目改名后 `config` 指向 `ai_session_miner.sqlite`，真实数据在 `blog_miner.sqlite`。重命名归位 + 增量采集，保住 25 个旧会话、新增 114 个。
2. **LLM 输出未脱敏**（见上"关键实现 3"）。

## 测试

```bash
$ uv run python -m pytest tests/ -q
74 passed

$ uv run ruff check src/ tests/ scripts/
All checks passed!
```

新增 17 个测试（candidates 4 / compose 7 / llm 后端 5 / extract 输出脱敏 1）。全程 mock LLM，不联网。

## 已知限制

- 长会话萃取有 17/77 候选 `failed`，多为对 `claude -p` 超时（默认 `LLM_TIMEOUT=120`）；可调大超时或对超长会话优化。
- 候选列表里 kimi 的 `session_id` 前缀 `session_` 占满 8 位显示；草稿文件名 slug 偏长。均不影响功能。

## 下一步

- **Phase 4**：飞书发布（MVP 走飞书 MCP 手动；后续接飞书 OpenAPI 半自动）。
- **Phase 5**：launchd / cron 每日固化快照 + 定期成文。
- **Phase 6**：技能挖掘（复用采集 / 脱敏 / SQLite，更依赖工具调用序列）。
```
