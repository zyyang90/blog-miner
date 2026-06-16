# Phase 2 实现计划：知识萃取

> 面向实现者（AI agent / 开发者）的指导文档。
> 前置阅读：`README.md`（第 6 节 Phase 2、第 7 节隐私）、`docs/phase1_plan.md`、`docs/phase1_completion.md`。
> 前置状态：Phase 1 已完成——会话已采集、脱敏、落入 SQLite（`session_snapshots`），每条 `turn.text` 均为**已脱敏**的纯文本视图。
> 预计工期：2–3 天。

## 0. 目标与范围

把 Phase 1 落库的会话，经**廉价规则初筛**选出候选，再用 **LLM** 萃取为结构化笔记（主题 / 问题 / 思路 / 关键代码 / 踩坑 / 博客价值评分），缓存进 SQLite，并支持导出为 Markdown/JSON 文件。

完成标准一句话：`uv run python -m ai_session_miner extract` 能把已采集会话萃取成结构化笔记、按 `content_hash` 增量缓存（不重复烧钱）、并可导出文件，且**送入 LLM 的内容全部经过脱敏自检**。

### 范围内
- 规则初筛 `prefilter`（无 LLM，便宜、确定性）
- LLM 客户端（**OpenAI 兼容接口**，云端默认、可切本地）
- 长会话分段总结（map-reduce）
- 结构化笔记模型 + SQLite 缓存表（按 `content_hash` 增量）
- 导出命令（Markdown / JSON）
- CLI 子命令 `extract` / `export`

### 范围外（不要做）
- 博客成文 / 按周聚合（Phase 3）
- 飞书发布（Phase 4）
- 调度（Phase 5）
- 重新设计采集 / 脱敏（Phase 1 已完成，直接复用）

---

## 1. 决策基线（已与用户确认）

| 决策点 | 选择 | 含义 |
| ------ | ---- | ---- |
| LLM 通道 | **云端 API 优先，可配置切本地** | 默认走云端 OpenAI 兼容接口（Kimi/DeepSeek/Claude 等）；`base_url`/`key`/`model` 全部可配，一行切到本地 Ollama。 |
| 产物落地 | **SQLite 缓存 + 可导出文件** | 萃取结果先入 `extracted_notes`（按 `content_hash` 增量缓存），再由 `export` 命令导出 Markdown/JSON。 |
| 隐私 | **送 LLM 前再过一次脱敏自检** | 云端默认意味着数据出本机，必须防御性地 `assert_clean`，残留即跳过该会话并告警，绝不裸发。 |

---

## 2. 交付物（目标文件树）

```
src/ai_session_miner/
├── extractor/
│   ├── __init__.py
│   ├── prefilter.py       # 规则初筛：候选打分（无 LLM）
│   ├── llm.py             # OpenAI 兼容客户端封装（含重试 / JSON 解析）
│   ├── chunker.py         # 长会话分段（token 预算感知）
│   ├── prompts.py         # 提示词模板
│   └── extract.py         # 编排：Session -> ExtractedNote
├── exporter.py            # 笔记导出为 Markdown / JSON
├── models.py              # + ExtractedNote
├── storage.py             # + extracted_notes 表 + 读取快照的方法
├── config.py              # + LLM 配置 + 初筛阈值
└── __main__.py            # + extract / export 子命令
tests/
├── test_prefilter.py      # 必须：打分规则
├── test_chunker.py        # 必须：分段不丢内容
├── test_extract.py        # 必须：mock LLM，验证编排 + 缓存幂等
└── test_exporter.py
```

新增依赖：`openai>=1.0`（OpenAI 兼容 SDK，云端/本地通用）。**测试不得联网**——LLM 一律 mock。

---

## 3. 数据流

```
session_snapshots (Phase 1, 已脱敏)
        ↓  Storage.iter_latest_sessions()   ← 每个 session 取最新快照
[规则初筛 prefilter]   ← 打分，挑出候选；非候选直接跳过（省钱第一关）
        ↓
[已缓存?]  ← 按 (tool, session_id, content_hash) 查 extracted_notes；命中则跳过（省钱第二关）
        ↓ 未缓存
[assert_clean 防御自检]  ← 送 LLM 前再验一次，残留即跳过 + 告警
        ↓
[长会话? → chunker 分段]  ← 超 token 预算则 map-reduce
        ↓
[LLM 萃取]  ← 结构化笔记（JSON）
        ↓
[写入 extracted_notes]  ← 带 content_hash，供增量缓存与 Phase 3 聚合
        ↓
[export 命令]  ← 可选导出 Markdown / JSON
```

**省钱三关**：初筛淘汰 → 缓存命中淘汰 → 仅候选分段送 LLM。这是 README「先过滤再分段总结」的落地。

---

## 4. 数据模型（`models.py` 追加）

```python
class ExtractedNote(BaseModel):
    session_id: str
    tool: Tool
    project: str
    content_hash: str          # 对应来源快照的指纹，用于增量缓存
    topic: str                 # 主题（一句话）
    problem: str               # 解决的问题
    key_insights: str          # 关键思路
    key_code: str              # 关键代码 / 命令（可为空）
    pitfalls: str              # 踩坑点（可为空）
    blog_worthiness: int       # 博客价值 1–5
    tags: list[str] = []       # 主题标签，便于 Phase 3 聚合
    model: str                 # 产出该笔记的模型标识
    prefilter_score: float     # 初筛得分，便于回溯
    extracted_at: datetime
```

`blog_worthiness` 是 Phase 3 选材的关键字段；`tags` 供按主题聚合。

---

## 5. 规则初筛（`extractor/prefilter.py`）——省钱第一关，无 LLM

目标：用**便宜、确定性**的信号挑出「可能值得写」的会话，把绝大多数闲聊/琐碎挡在 LLM 之外。

```python
def score_session(session: Session) -> PrefilterResult: ...
class PrefilterResult(BaseModel):
    score: float          # 0–100
    reasons: list[str]    # 命中了哪些信号，便于调参
    is_candidate: bool    # score >= 阈值
```

**建议信号（加权求和，权重可配）**：
| 信号 | 说明 | 倾向 |
| ---- | ---- | ---- |
| turn 数 | 太少（如 < 4）多为一问一答/闲聊 | 少→降分 |
| 总文本长度 | 落在合理区间（太短无料，太长可能是杂活） | 适中→加分 |
| 含代码/diff | `text` 出现 ` ``` `、`diff --git`、`@@`、文件路径 | 有→加分 |
| 含报错关键词 | `Error`/`Traceback`/`Exception`/`panic`/`failed`/`报错` | 有→加分 |
| 含解决信号 | 出现工具调用编辑文件、`fixed`/`works now`/`通过`/测试绿 | 有→加分 |
| 纯命令/琐碎 | 整段是 `/command`、单纯文件浏览、无结论 | 是→降分 |

- 阈值 `PREFILTER_MIN_SCORE` 可配（默认给一个保守值，宁可多送几条）。
- **只读 `turn.text`，不读 `turn.raw`**（raw 体积大，且 text 已是脱敏可读视图）。
- `--dry-run` 时只跑初筛，打印每条 `score + reasons`，方便人工校准阈值——**这是上线前调参的主要手段**。

---

## 6. LLM 客户端（`extractor/llm.py`）

**OpenAI 兼容接口**，云端/本地通用。配置全部走 `config.py` + 环境变量：

```python
# config.py 追加
self.llm_base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1")  # 云端默认示例
self.llm_api_key  = os.environ.get("LLM_API_KEY", "")
self.llm_model    = os.environ.get("LLM_MODEL", "deepseek-chat")
self.llm_max_tokens = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
# 切本地：LLM_BASE_URL=http://localhost:11434/v1  LLM_MODEL=qwen2.5  LLM_API_KEY=ollama
```

要点：
- 用 `openai` SDK：`OpenAI(base_url=..., api_key=...)`，`chat.completions.create(...)`。
- **结构化输出走「要求返回 JSON + 容错解析 + 重试」**，不要依赖某家专有的 tool-calling/JSON-schema 模式——否则切到 Ollama/DeepSeek 会挂。解析失败重试 N 次（可配），仍失败则记为该会话萃取失败、跳过、不阻断整体。
- 不硬编码任何厂商专属特性，保持模型无关。
- 若选 Claude，可通过其 OpenAI 兼容端点接入，或后续单独加 Anthropic 适配；本阶段以 OpenAI 兼容为准。
- 失败要可观测：打印模型、耗时、token 估算、失败原因。

> 注：API key 经 `LLM_API_KEY` 环境变量注入，**不进仓库、不进日志**。`.env.example` 里给占位。

---

## 7. 长会话分段（`extractor/chunker.py`）

Phase 1 实测有 **921 turn / 402 turn** 的大会话，整段送 LLM 会超长且昂贵。

- 估算 token（可用简单 `len(text)//k` 估算，或可选引入 `tiktoken`；估算即可，不必精确）。
- 若整段 ≤ 预算：直接萃取（single-shot）。
- 若超预算：**map-reduce**——
  - map：按 turn 边界切成若干 chunk（不要切断单条 turn），各自做「局部要点摘要」；
  - reduce：把局部摘要合并，再做一次「最终结构化萃取」。
- **绝不静默截断**：若因预算丢弃了内容，必须 `log` 出来（呼应 README「No silent caps」）。
- chunk 大小、预算阈值可配。

---

## 8. 存储（`storage.py` 追加）

新增缓存表：
```sql
CREATE TABLE IF NOT EXISTS extracted_notes (
    tool TEXT NOT NULL,
    session_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,     -- 来源快照指纹；hash 变了才重萃取
    note_json TEXT NOT NULL,        -- ExtractedNote.model_dump_json()
    model TEXT,
    extracted_at TEXT,
    PRIMARY KEY (tool, session_id, content_hash)
);
```

新增读取方法：
- `iter_latest_sessions() -> Iterator[Session]`：每个 `(tool, session_id)` 取 `snapshot_at` 最新的一条，反序列化为 `Session`。
- `get_cached_note(tool, session_id, content_hash) -> ExtractedNote | None`：缓存命中检查。
- `save_note(note)`：写入/覆盖。
- `iter_notes(min_worthiness=None) -> Iterator[ExtractedNote]`：供 `export` 与 Phase 3。

**增量缓存逻辑**：萃取前先 `get_cached_note`，命中（且 `content_hash` 一致）则跳过 LLM；`--force` 可强制重萃。这是控成本的核心——会话没变就绝不重复调用。

---

## 9. 导出（`exporter.py`）

把 `extracted_notes` 导出为人类可读文件，落到 `notes/`（**加入 `.gitignore`**，因含会话衍生内容）。
- Markdown：每条笔记一段，含主题/问题/思路/代码/踩坑/评分/标签。
- JSON：结构化全量，供 Phase 3 程序化聚合。
- 支持 `--min-score`（按 `blog_worthiness` 过滤）、`--tool`、`--format md|json`。

---

## 10. 提示词（`extractor/prompts.py`）

固定模板，要求 LLM **只输出 JSON**，字段对齐 `ExtractedNote`。结构参考 README 第 6 节 Phase 2：

```
你是一名技术编辑。下面是一段已脱敏的 agent 会话记录。
请判断它是否值得写成技术博客，并萃取要点。严格输出如下 JSON（不要额外文字）：
{
  "topic": "一句话主题",
  "problem": "解决的问题",
  "key_insights": "关键思路",
  "key_code": "关键代码或命令，没有则空串",
  "pitfalls": "踩坑点，没有则空串",
  "blog_worthiness": 1-5 的整数,
  "tags": ["标签1","标签2"]
}
会话内容：
<<已脱敏文本>>
```

要点：明确「已脱敏」「只输出 JSON」「评分含义（5=很值得写，1=琐碎）」。占位符注入的永远是 `turn.text`，**绝不是 `turn.raw`**。

---

## 11. CLI（`__main__.py` 追加）

```
uv run python -m ai_session_miner extract [--days N] [--min-score S] [--limit N] [--model M] [--force] [--dry-run]
uv run python -m ai_session_miner export  [--min-score S] [--tool T] [--format md|json] [--out PATH]
```
- `extract --dry-run`：只跑初筛，打印候选与得分，**不调 LLM**（调参 + 预估成本用）。
- `extract --limit N`：本次最多萃取 N 条候选（控成本/试跑）。
- `extract --force`：忽略缓存重萃。
- 统计输出：候选数 / 缓存命中 / 实际调用 / 失败 / 跳过（脱敏拦截）。

---

## 12. 隐私与安全（本阶段重点）

云端 API 是默认通道，数据会出本机，因此：
1. **送 LLM 前必 `assert_clean`**（复用 Phase 1 的 `anonymizer.assert_clean` + 词典）。命中残留 → 跳过该会话、计入 `blocked` 统计、告警，**绝不裸发**。
2. **只发 `turn.text`**（已脱敏视图），永不发 `raw`。
3. 数据敏感度高时，文档需提示用户切本地：`LLM_BASE_URL=http://localhost:11434/v1`。
4. API key 仅经环境变量，不入库、不入日志、不进仓库；`.env.example` 给占位。
5. `notes/` 导出目录加入 `.gitignore`。

---

## 13. 测试要求（`tests/`）

**全部 mock LLM，禁止联网。**
- `test_prefilter.py`：构造「含代码+报错的长会话」应判候选；「两轮闲聊」应判非候选；验证 `reasons`。
- `test_chunker.py`：超预算会话被切成多段且**不丢 turn、不切断单条 turn**；未超预算时不分段。
- `test_extract.py`：
  - mock LLM 返回固定 JSON，验证编排产出 `ExtractedNote`；
  - **缓存幂等**：同一 `content_hash` 第二次 extract 不调用 LLM（断言 mock 调用次数为 0）；
  - `content_hash` 变化后会重萃；
  - LLM 返回坏 JSON 时按重试→失败跳过，不崩溃；
  - **脱敏拦截**：注入含公司域名的会话，断言被 `assert_clean` 拦截、未进入 LLM 调用。
- `test_exporter.py`：导出 Markdown/JSON 结构正确，`--min-score` 过滤生效。

---

## 14. 验收标准（Definition of Done）

- [ ] `uv run python -m ai_session_miner extract` 跑通：初筛 → 候选 → LLM → 笔记入库。
- [ ] 二次运行：未变会话全部缓存命中，**LLM 零调用**；`--force` 可强制重萃。
- [ ] `extract --dry-run` 只打印候选与得分，不发起任何网络调用。
- [ ] 长会话（如 921 turn）走分段，不静默截断；丢弃有 `log`。
- [ ] 送 LLM 前一律 `assert_clean`；残留会话被拦截并计入统计。
- [ ] 只发 `turn.text`，无 `raw` 外泄。
- [ ] `export` 能产出 Markdown 与 JSON，`--min-score` 过滤生效。
- [ ] LLM 通道可一行配置切本地 Ollama（`base_url`/`model`/`key`）。
- [ ] `pytest` 全绿且**不联网**；`ruff` clean。
- [ ] `.env.example`、`notes/` gitignore 就位。

---

## 15. 实现者须知（踩坑清单）

1. **永远用 `turn.text`，不用 `turn.raw`**——raw 体积大且非必要；text 已是脱敏可读视图。
2. **`Session.events` 与本阶段无关，不要送 LLM**。Phase 1 已新增 `Session.events` 字段（已脱敏），存的是 Kimi 的工具调用序列（`tool.call`/`tool.result`）和压缩事件——那是**技能挖掘（Phase 6）**的原料，**博客萃取用不到**。实测单个 Kimi 会话有上千条 event，误塞进 prompt 会爆 token、烧钱、还冲淡主题。博客萃取只用 `turn.text`。
3. **结构化输出别依赖厂商专有模式**：用「JSON + 容错解析 + 重试」，否则切 Ollama/DeepSeek 会挂。
4. **缓存键是 `content_hash`**（Phase 1 已有，已含 `events` 数量），会话没变就别重复烧钱。
5. **大会话必须分段**，实测有 900+ turn 的；估算 token 即可，不必精确。
6. **测试不许联网**，LLM 全 mock，否则 CI 不稳定、还烧钱。
7. **云端默认 = 数据出本机**，`assert_clean` 是硬门槛，不是可选润色。
8. **API key 只走环境变量**，不入库/日志/仓库。
9. 复用既有件：`anonymizer.assert_clean`、`Storage`、`Session/Turn`、`config.CONFIG`——不要重造。
10. 不要把范围蔓延到 Phase 3 的聚合成文；本阶段产出「单会话笔记」即止。
```
