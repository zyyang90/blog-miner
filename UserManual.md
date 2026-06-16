# ai-session-miner 使用手册

从本地 Claude / Kimi 的 agent 会话里，提炼知识 → 生成博客草稿（产出线①）/ 挖掘可复用 skill（产出线②，Phase 6）。本手册讲**本地怎么用**。

> 当前可用：`collect`、`extract`、`export`。`compose`（博客成文）随 **Phase 3** 落地，见文末状态表。

---

## 1. 环境准备

- macOS / Linux，Python ≥ 3.10
- [`uv`](https://docs.astral.sh/uv/)（包管理 / 运行器）
- 一个 OpenAI 兼容的 LLM（云端如 DeepSeek / Kimi，或本地 Ollama）——**仅 `extract`/`compose` 需要**，`collect` 不需要

```bash
# 进入项目
cd /path/to/ai-session-miner

# 同步依赖（首次）
uv sync
# 跑一下测试确认环境 OK
uv run pytest -q
```

之后所有命令都用 `uv run ai-session-miner <子命令>`。

---

## 2. 配置

### 2.1 LLM 凭据（`.env`）

复制示例并填入你的 key：

```bash
cp .env.example .env
# 编辑 .env，至少填 LLM_API_KEY
```

`.env.example` 内容（按需改）：

```bash
# 云端默认（DeepSeek）
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=your-api-key-here
LLM_MODEL=deepseek-chat

# 或者切本地 Ollama（数据不出本机，最稳私）
# LLM_BASE_URL=http://localhost:11434/v1
# LLM_API_KEY=ollama
# LLM_MODEL=qwen2.5
```

> `.env` 已在 `.gitignore`，不会进仓库。key 只走环境变量，不入库 / 不入日志。

加载 `.env`：当前未内置自动加载，运行时用 `set -a; source .env; set +a` 注入，或直接 `export LLM_API_KEY=...`。

### 2.2 专有词词典（重要，关乎脱敏）

`config/proprietary_terms.txt`：每行一个公司产品名 / 内部代号 / 客户名（如 `taosx`、`taos-xservice`）。正则抓不到这类词，词典是它们**唯一的防线**。送 LLM / 出仓库的内容都会按它脱敏，并做反向校验，命中残留即报错中止。

> 只放具体专有词，别放 `taos` 这种短通用词，否则会误伤正常文本。

### 2.3 可选环境变量（都有默认值）

| 变量 | 默认 | 含义 |
| ---- | ---- | ---- |
| `CLAUDE_HOME` | `~/.claude` | Claude 会话根目录 |
| `KIMI_CODE_HOME` | `~/.kimi-code` | Kimi 会话根目录 |
| `AI_SESSION_MINER_DATA` | `data` | 数据目录 |
| `AI_SESSION_MINER_DB` | `data/ai_session_miner.sqlite` | SQLite 路径 |
| `AI_SESSION_MINER_TERMS` | `config/proprietary_terms.txt` | 词典路径 |
| `PREFILTER_MIN_SCORE` | `30.0` | 萃取初筛门槛 |
| `CHUNK_TOKEN_BUDGET` / `CHUNK_SIZE` | `4000` / `2000` | 长会话分段预算 |

---

## 3. 完整流程

```
collect（采集+脱敏，无需 LLM）
   → extract（初筛 + LLM 萃取为笔记，可缓存）
   → export（导出笔记看一眼）
   → compose（选题 + 成文，Phase 3）
   → 人工润色 → 飞书发布
```

### 步骤 1 · 采集 `collect`

扫描本机最近 N 天的 Claude / Kimi 会话，**脱敏后**固化进 SQLite。无需 LLM。

```bash
# 采集最近 7 天的全部工具会话
uv run ai-session-miner collect --days 7

# 只采 Kimi；或先 dry-run 看看会采到什么（不写库）
uv run ai-session-miner collect --tool kimi
uv run ai-session-miner collect --days 7 --dry-run
```

输出会报告 discovered / inserted / skipped / failed。`failed > 0` 通常是脱敏自检拦截（说明有残留敏感词没被词典覆盖，去补 `proprietary_terms.txt`）。重复跑会自动去重（会话没变则 skip）。

参数：`--days N`、`--tool claude|kimi|all`、`--dry-run`、`--terms <词典路径>`。

### 步骤 2 · 萃取 `extract`

把采集到的会话用 LLM 萃取成结构化笔记（主题/问题/思路/关键代码/踩坑/博客价值评分）。**需要 LLM。**

```bash
# 先 dry-run：只跑规则初筛，列出候选与得分，不调用 LLM、不花钱
uv run ai-session-miner extract --days 7 --dry-run

# 正式萃取（会调用 LLM）；先用 --limit 小跑试水
uv run ai-session-miner extract --days 7 --limit 3
uv run ai-session-miner extract --days 7
```

省钱机制（自动）：初筛淘汰闲聊 → 已萃取过且会话没变则命中缓存不重复调用 → 仅候选才送 LLM。想强制重萃用 `--force`。

参数：`--days N`、`--tool`、`--dry-run`、`--force`、`--limit N`、`--model <覆盖模型>`、`--min-score <初筛阈值>`。

> 隐私：送 LLM 前对内容再做一次脱敏自检，残留即跳过该会话（计入 blocked）。只发脱敏后的对话文本，绝不发原始记录。

### 步骤 3 · 导出 `export`

把萃取的笔记导出成文件，方便浏览/挑选。

```bash
# 导出为 Markdown（默认 notes/extracted_notes.md）
uv run ai-session-miner export --format md

# 只看高分的（blog_worthiness ≥ 4），或导出 JSON
uv run ai-session-miner export --min-score 4
uv run ai-session-miner export --format json --out notes/notes.json
```

参数：`--out <路径>`、`--format md|json`、`--min-score N`、`--tool claude|kimi`。

### 步骤 4 · 成文 `compose`（Phase 3，完成后可用）

一篇博客只写**一个主题**。流程：列出候选主题 → **你选一个方向** → 就该主题成文，落到 `drafts/`。

```bash
# 只列候选主题（评分/来源/标签），不成文
uv run ai-session-miner compose --list

# 交互选题并成文
uv run ai-session-miner compose

# 非交互直选某条
uv run ai-session-miner compose --note <session_id>
```

文风要求见 README 第 12 节：单主题、第一人称、实事求是（如实写有效/没搞懂/待研究），写**分析与见解**，不写手册/功能介绍/规章，不搬运。生成的是草稿，**供你润色**。

### 步骤 5 · 发布（人工）

草稿在 `drafts/` 下，人工润色后：用已配置的**飞书 MCP** 手动创建文档发布（先发到个人空间/私有文件夹，确认后再移动）。后续可选接飞书 OpenAPI 半自动（Phase 4）。

---

## 4. 数据都存在哪

| 位置 | 内容 | 是否进仓库 |
| ---- | ---- | ---------- |
| `data/ai_session_miner.sqlite` | 会话快照 + 萃取笔记缓存 | 否（gitignore） |
| `notes/` | `export` 出的笔记文件 | 否 |
| `drafts/` | `compose` 出的博客草稿 | 否 |
| `samples/` | 探查样本 | 否 |
| `.env` | LLM 凭据 | 否 |

> 这些都已在 `.gitignore`。**不要把原始会话、含真实数据的草稿提交进仓库。**

---

## 5. 隐私与安全（务必读）

1. **脱敏是默认且强制**：采集即脱去 key/密码/IP/邮箱/内网域名；专有词靠 `config/proprietary_terms.txt` 词典。
2. **反向校验**：脱敏后会 grep 已知敏感词，有残留就**报错中止**而非默默写入。看到 `failed`/`blocked` 多半是这里——去补词典。
3. **数据出本机的环节只有 LLM 调用**。公司数据敏感时，把 `LLM_BASE_URL` 指到本地 Ollama，数据完全不出本机。
4. **博客/skill 都要人工确认后才发布**，工具只产草稿。

---

## 6. 常见问题

- **`extract` 报 `LLM_API_KEY not set`**：没注入 `.env`。`set -a; source .env; set +a` 后重试；本地 Ollama 也要给个非空 key（如 `ollama`）。
- **`collect` 采到 0 条**：确认 `~/.claude/projects`、`~/.kimi-code/sessions` 有最近 N 天的会话；或调大 `--days`。
- **`failed`/`blocked` 不为 0**：脱敏自检发现残留敏感词，把对应公司词加进 `config/proprietary_terms.txt` 重跑。
- **想省钱/试水**：`extract --dry-run`（不花钱看候选）→ `--limit 3` 小跑 → 满意再全量。会话没改不会重复扣费（缓存）。
- **中文会话很长**：已按 CJK 估算 token 并自动分段（map-reduce），不会静默截断。

---

## 7. 命令速查 & 状态

| 命令 | 作用 | 状态 |
| ---- | ---- | ---- |
| `collect` | 采集 + 脱敏 + 固化快照 | ✅ 可用 |
| `extract` | 初筛 + LLM 萃取为笔记（带缓存） | ✅ 可用 |
| `export` | 导出笔记为 md/json | ✅ 可用 |
| `compose` | 选题 + 单主题成文到 `drafts/` | 🚧 Phase 3 |
| skill 挖掘 | 会话 → `SKILL.md` → 公司仓库 | 🚧 Phase 6 |
| 飞书发布 | 草稿 → 飞书文档 | 手动（MCP）；Phase 4 半自动 |

> 完整设计见 `README.md` 与 `docs/phase*_plan.md`。
