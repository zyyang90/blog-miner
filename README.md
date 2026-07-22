# ai-session-miner

> 自动收集 Claude Code CLI、Kimi Code CLI 等 agent 会话，从中提炼有价值的知识。两条产出线：**①** 汇集成可发布到公司飞书文档的博客草稿；**②** 挖掘出可复用的 AI agent skill，发布到公司 skill 仓库。

## 1. 为什么要做这个项目

日常工作中，大量时间花在用 agent 处理各种问题。agent 会话天然是**带完整上下文的问题解决记录**，比临时笔记更适合做知识沉淀。

本项目目标：

- **每日自动扫描**本地 agent 会话并固化快照（防止长会话被 compact 后丢失早期内容）；
- **自动提炼**问题、解决方案、关键代码、踩坑点；
- **产出线 ①（博客）**：自动生成**单主题**博客 Markdown 草稿，人工确认后发布到公司飞书文档（内容要求与范例见 [第 12 节](#12-博客内容要求与范例)）；
- **产出线 ②（技能）**：从会话中挖掘可复用的 AI agent skill（`SKILL.md`），人工确认后发布到公司 skill 仓库（详见 [第 11 节](#11-技能挖掘与发布skill-mining)）。

当前聚焦 **Claude Code CLI** 与 **Kimi Code CLI** 两个高频工具，Qwen / Codex / Cursor 等作为未来扩展（见 [第 9 节](#9-未来扩展)）。

## 2. 各 CLI 会话存储位置

> 以下路径基于本机实测（2026-06），会随版本变化，实现前请再用 `ls` 验证。

| Agent               | 默认会话存储位置                                                  | 关键文件                                                                       |
| ------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| **Claude Code CLI** | `~/.claude/projects/<项目路径编码>/<session-id>.jsonl`            | `.jsonl` 会话日志（每行一条记录，含 meta / user / assistant / tool / summary） |
| **Kimi Code CLI**   | `~/.kimi-code/sessions/<workDirKey>/session_<sessionId>/`         | `agents/main/wire.jsonl`（主会话）<br>`state.json`（元数据）                   |

注意：

- Kimi 的会话目录名带 `session_` 前缀（即 `session_<sessionId>/`），不要漏掉；根目录 `~/.kimi-code/session_index.jsonl` 当前版本**仍然存在**，可作为辅助索引，但不应作为唯一来源（未来版本可能移除）。
- Kimi 可通过 `KIMI_CODE_HOME` 环境变量改变根目录。
- Claude 桌面版和 CLI 偶尔会用不同的项目路径编码，CLI 会话优先从 `~/.claude/projects` 读取。

## 3. 整体架构

```text
[Claude / Kimi 会话文件]
        ↓
[适配器 Collector]        ← 每个 CLI 一个适配器，解析不同格式；保留原始记录
        ↓
[归一化 Normalizer]       ← 统一为：时间/项目/角色/内容；同时做脱敏（API key/密码/IP/内网域名）
        ↓
[过滤与去重 Filter]       ← 规则初筛（长度/是否含代码/是否解决报错）+ 去掉空会话、闲聊、重复
        ├────────────────────────────┐
        ↓ 产出线①                     ↓ 产出线②
[知识萃取 Extractor]          [技能挖掘 SkillMiner]    ← 识别可复用的工作流 / 工具用法序列
        ↓                            ↓
[博客生成 Composer]          [SKILL.md 生成 + 分类路由] ← 通用 / 项目相关 → 不同仓库
        ↓                            ↓
[人工确认 → 飞书发布]          [人工确认 → 发布到 skill git 仓库]
        ↑                            ↑
[定时调度 Scheduler]      ← 每日固化快照 + 每周成文 / 成技能
```

> 设计要点：Collector 接口应把「数据源是文件还是数据库」抽象掉。当前 Claude / Kimi 都是 jsonl，但未来的 Codex 是 SQLite，提前抽象可避免返工（见第 9 节）。
> 两条产出线共享前四级（采集→归一化→脱敏→过滤），在「萃取」处分叉。技能挖掘比博客更依赖**工具调用序列**（哪个工具、什么参数、什么顺序），对原始数据的完整度要求更高（见 [第 11 节](#11-技能挖掘与发布skill-mining)）。

## 4. 推荐技术栈

建议用 **Python**，原因：

- JSONL 解析、文件遍历、LLM SDK 都很成熟；
- 本地 SQLite 即可做索引；
- 与飞书 Python SDK / OpenAPI 对接方便。

| 模块          | 推荐方案                                                              |
| ------------- | --------------------------------------------------------------------- |
| 项目脚手架    | `uv` + `pyproject.toml`                                                |
| 数据模型      | Pydantic                                                              |
| 本地数据库    | SQLite（记录已处理 session、固化会话快照、避免重复）                   |
| 脱敏          | 正则规则集（API key / 密码 / IP / 内网域名 / token），可配置可扩展     |
| LLM 调用      | 双后端：OpenAI 兼容接口（DeepSeek / Kimi / Ollama 等），**或本机 `claude -p` headless 复用 Claude 订阅（零 key）**；`LLM_BACKEND=auto` 自动选择 |
| Markdown 生成 | Jinja2 模板                                                          |
| 飞书发布      | MVP：飞书 MCP 工具手动发布；后续：飞书自建应用 OpenAPI                  |
| 定时调度      | macOS `launchd` / Linux `cron`                                        |

## 5. 数据模型

实际 jsonl **不是线性列表**：记录通过 `parentUuid` 构成一棵树（含子 agent / sidechain），首行常是 meta 记录，`type` 字段异构（meta / user / assistant / tool_use / tool_result / summary），`content` 是结构化 block 数组而非纯字符串。因此模型须保留原始结构，归一化只额外提供一个纯文本视图：

```python
class Turn(BaseModel):
    role: Literal["user", "assistant", "system", "tool"]
    text: str                 # 供 LLM 阅读的扁平文本视图（已脱敏）
    raw: dict                 # 原始记录，便于日后换提取策略重跑
    timestamp: datetime | None
    parent_uuid: str | None   # 还原会话树结构
    tokens: int | None

class Session(BaseModel):
    session_id: str
    tool: Literal["claude", "kimi"]
    project: str
    created_at: datetime
    turns: list[Turn]         # 按 parentUuid 还原后的线性主链；分支信息保留在 raw 中
```

> 关键原则：**采集期不丢原始数据**。`raw` 保留全量记录，`text` 仅作衍生视图，这样 Phase 2 调整提取 prompt 时无需重新采集。

## 6. 分阶段实现路线

### Phase 0：格式探查（1 天）

- 用脚本列出本机最近一周的 Claude / Kimi 会话文件；
- 打印每条 `.jsonl` 的 `type` 分布与字段结构，确认实际格式；
- 输出脱敏后的示例保存到 `samples/`（注意：示例也要脱敏，见第 7 节）。

### Phase 1：采集、归一化与脱敏（3–4 天）

- 为 Claude / Kimi 各写一个 `Collector`，按 `parentUuid` 还原会话；
- 统一为第 5 节的内部模型，**原始记录存入 `raw`**；
- **脱敏（本阶段必做）**：在归一化时用正则规则脱去 API key、密码、IP、内网域名、token、邮箱等；
- **专有词典脱敏**：正则抓不到公司产品名 / 内部代号 / 客户名（如 `taos-xservice`），需维护一份可配置的专有词词典做精确替换；
- **反向校验**：脱敏后用已知敏感词清单 grep 自检，有残留则流程报错而非默默放行；
- SQLite 记录 `processed_sessions`，避免重复处理。

> 详细实现指引见 [`docs/phase1_plan.md`](docs/phase1_plan.md)。

### Phase 2：知识萃取（2–3 天）

- **先规则初筛再调 LLM**：用会话长度、是否含代码 diff、是否解决了报错等廉价信号筛出候选，只把候选送大模型，控制 token 成本；
- 把候选会话传给 LLM，生成结构化笔记：

```text
- 主题：
- 解决的问题：
- 关键思路：
- 关键代码/命令：
- 踩坑点：
- 适合写成博客的亮点（1-5 分）：
```

- 对长会话做分段总结，再合并；
- 用评分筛选"值得写"的素材。

### Phase 3：博客生成 ✅ 已完成（详见 [`docs/phase3_completion.md`](docs/phase3_completion.md)）

- **一篇博客只围绕一个主题**（不做按周拼盘），结构与文风对齐第 12 节的要求与范例；
- **生成前先由人选题**：列出候选主题（来自 Phase 2 的高分笔记），用户挑选一个方向，再就该方向成文；
- 用 Jinja2 生成单主题 Markdown 草稿，结构例如：

```markdown
# <一个明确的主题标题>

## 前言（为什么写 / 遇到的问题）
...
## 分析 / 方法 / 讨论（正文，含关键代码、踩坑、取舍）
...
## 总结（收获与仍待探索的点）
...
## 参考
...
```

- 草稿生成到本地 `drafts/`，供人工润色；
- 详细实现指引见 [`docs/phase3_plan.md`](docs/phase3_plan.md)，完成报告见 [`docs/phase3_completion.md`](docs/phase3_completion.md)。

**compose 用法**（完整说明见 [`UserManual.md`](UserManual.md)）：

```bash
uv run ai-session-miner compose --list                  # 列候选主题（评分/来源/tags）
uv run ai-session-miner compose                          # 交互选题 → 单主题成文
uv run ai-session-miner compose --topic <关键词>         # 非交互按主题直选
uv run ai-session-miner compose --note <session_id>      # 非交互按会话直选
uv run ai-session-miner compose --with-session           # 附会话正文增强细节（更贵）
```

> Claude Code 后端：未配 `LLM_API_KEY` 时，`extract`/`compose` 自动改走本机 `claude -p`（复用订阅），无需额外 key。

### Phase 4：飞书发布（人工确认）

- **MVP**：生成本地 Markdown 后，用已配置的飞书 MCP 工具手动创建文档，人工确认内容与权限后发布；
- **后续（可选）**：注册飞书自建应用，获取 `app_id` / `app_secret`，调用「创建文档」接口写入指定私有文件夹，自动化 Markdown → 飞书格式转换（标题、代码块、列表、表格）。

### Phase 5：调度与闭环（1–2 天）

- 每日凌晨扫描新会话并**固化快照**（趁未被 compact）；
- 每周五/周日生成博客草稿；
- 人工确认后手动触发发布。

### Phase 6：技能挖掘与发布（独立支线，详见 [第 11 节](#11-技能挖掘与发布skill-mining)）

- 从会话中识别「可复用的工作流 / 工具用法」候选；
- LLM 萃取并生成符合 skill 目录规范的 `SKILL.md`；
- 分类路由：通用 → 公共仓库；TSDB/taosx/tdengine 相关 → TSDB 仓库；
- 人工确认后，以 PR / 分支形式提交到对应 git 仓库。

## 7. 隐私与安全

1. **脱敏是 Phase 1 的硬性要求**（不是可选项）：会话里可能有代码仓库内部地址、密钥、业务数据、未公开方案。
   - 归一化阶段即用关键词/正则脱敏（API key、密码、IP、内网域名、token、邮箱等）；
   - **正则有边界**：产品名、内部代号、私有路径等没有可匹配模式，正则永远漏。凡是会**送进 LLM / 发到飞书**的内容，必须额外过一遍「专有词词典」精确替换，并在脱敏后做**反向校验**（grep 已知敏感词，有残留即报错）。本地 `samples/` 因已 gitignore 不受此约束，但出仓库的数据一律适用；
   - 若公司数据敏感，优先用本地模型或已签约的企业 API。

2. **飞书文档权限**：
   - 创建文档时注意文件夹权限，避免公开到全公司；
   - 先发布到个人空间或指定私有文件夹，确认后再移动。

3. **不要把原始会话文件提交到仓库**：仓库中只应存放代码、配置和**脱敏后**的示例数据（`samples/` 也要脱敏）。

## 8. 常见坑

- **格式变更**：agent 升级后 `.jsonl` 字段可能变化，收集器要做好降级/容错。
- **上下文压缩**：Claude/Kimi 长会话会被 compact，早期内容可能只剩摘要——这正是「每日固化快照」存在的理由，别只在周末才读。
- **多工具重复**：同一个问题可能先在 Kimi 问、又在 Claude 问，需要去重或合并。
- **Token 与成本**：整周会话全部送 LLM 会很贵，务必先规则初筛、再分段总结。
- **飞书格式**：Markdown 中的代码块、表格、图片在飞书 Doc 里需要额外转换。

## 9. 未来扩展

- **Qwen CLI**：`~/.qwen/projects/<PROJECT_PATH>/chats/<CHAT_ID>.jsonl`（格式与 Claude 接近，含 `uuid`/`parentUuid`/`sessionId`/`timestamp`/`message`，旁边有 `.runtime.json` 伴随文件）。
- **Codex**：会话存于 `~/.codex` 下的 **SQLite**（`logs_2.sqlite` / `state_5.sqlite`），与 jsonl 完全不同的读取路径——这是把 Collector 数据源抽象化的主要动机。
- **Cursor**：`~/.cursor`，待探查。

## 10. MVP 范围

最小可用版本聚焦打通「采集 → 萃取 → 成文」，发布走人工：

1. `collectors/`：分别读取 Claude / Kimi 会话；
2. SQLite 索引 + 会话快照，避免重复处理、防 compact 丢失；
3. Phase 1 脱敏；
4. 规则初筛 + LLM 总结脚本；
5. Markdown 博客草稿生成命令；
6. 人工用飞书 MCP 手动发布；
7. `.env.example`：配置模型 API（飞书凭据待 Phase 4 后续自动化时再加）。

> 技能挖掘（第 11 节 / Phase 6）是 MVP 之后的独立支线，不阻塞博客主线打通。

## 11. 技能挖掘与发布（Skill Mining）

从会话中沉淀「可复用的工作方法」，产出标准 skill，发布到公司 skill 仓库，供团队（及各类 agent）直接调用。这是与博客并列的第二条产出线。

### 11.1 什么样的会话值得抽成 skill

博客看重「故事性 / 踩坑过程」，skill 看重「**可复用的操作范式**」。优先识别：

- 稳定可复用的**工具调用序列**（如「定位某类问题 → 跑某命令 → 改某文件」的固定套路）；
- 反复出现的工作流（多次会话里重复的同类操作）；
- 有明确「输入 → 步骤 → 产物」结构的任务。
- 一次性的、强项目上下文的杂活**不**适合（那是博客素材，不是 skill）。

### 11.2 产出格式（skill 目录规范）

每个 skill 一个目录，含 `SKILL.md`（frontmatter + 正文），与本机现有 skill 一致：

```markdown
---
name: <kebab-case-skill-名>
description: "<一句话作用>。Triggers on: <触发关键词，逗号分隔>"
---

# <Skill 标题>

## 适用场景
## 步骤 / 用法
## 示例命令
## 注意事项
```

`description` 里的 **Triggers on:** 关键词决定 skill 何时被路由命中，必须由 LLM 从会话里提炼准确。

### 11.3 两个目标仓库与分类路由

| 仓库 | 地址 | 存放 |
| ---- | ---- | ---- |
| **公共 skill 仓库** | `git.tdengine.net/taosdata/agent-skills-internal` → `skills/` | **通用** skill：与具体产品无关的工作方法 / 工具用法，全公司可用 |
| **TSDB 项目仓库** | `git.tdengine.net/rd-public/tsdb` → `.agents/skills/` | **项目相关** skill：taosx / tdengine tsdb 等研发专用 |

**路由判定**：每个候选 skill 需分类为「通用」还是「TSDB 相关」。可复用 Phase 1 的**专有词词典**作信号——大量命中 `taosx`/`tsdb`/`tdengine` 等专有词 → 路由到 TSDB 仓库；否则归公共仓库。判定结果由人工最终确认。

### 11.4 隐私与发布（比博客更严）

> ⚠️ skill 仓库是**团队共享 / 公司公共**的，泄漏面比飞书草稿更大，要求更高。

1. **脱敏 + 反向校验照旧适用**（复用 Phase 1）：API key / 密码 / IP / 邮箱 / 内网域名 / 专有词。
2. **额外要求「泛化」**：skill 必须剥离一次性上下文（具体路径、临时分支名、个人/客户信息），抽象成通用步骤——这是内容层的处理，不只是脱敏。送公共仓库的 skill 尤其要去掉 TSDB 专有细节。
3. **发布走 PR / 分支，人工确认后合并**，绝不直接 push main；先在分支或 fork 上由人 review skill 内容与归属仓库是否正确。
4. 仓库写入用 git（克隆 → 写文件 → 提交 PR），凭据走环境变量，不入库 / 不入日志。

### 11.5 对前序阶段的依赖

技能挖掘**复用** Phase 0/1 的采集、归一化、脱敏、SQLite，不重造。但它比博客更依赖**工具调用细节**：

- **Claude**：`tool_use` / `tool_result` 已在 `turn.raw` 中，满足需求；
- **Kimi**：工具调用细节在 `context.append_loop_event`（`tool.call` / `tool.result`，含工具名与参数），已由 `KimiCollector` 保留进 `Session.events`（Phase 1 已落地）。

## 12. 博客内容要求与范例

博客生成（Phase 3）必须遵守以下要求。

### 12.1 一篇博客只写一个主题

每篇博客**聚焦单一主题**，从「前言（动机/问题）→ 分析或方法（正文）→ 总结（收获与待探索）→ 参考」展开，不做「本周多个不相关话题拼盘」。生成前先由人从候选主题里选定一个方向（见 [12.4](#124-生成前先由人选题)）。

### 12.2 内容文化与导向（实事求是）

公司倡导**公开、透明**的文化，主张「实事求是」。鼓励把对**某些问题/现象的分析、讨论与解决办法**，以及对**产品、行业、公司管理、未来发展**等的**见解与看法**诉诸文字、与大家共享。文风可第一人称、坦诚（如实写明哪些有效、哪些没搞懂、哪些仍待研究）。

### 12.3 什么不适合发

- **属于本职工作输出**的内容：用户案例、功能介绍、用户手册、规章制度等——**不适合**作为博客发布；
- **不鼓励搬运**：不要从其他网站整段、整篇复制内容过来（可引用并注明出处）。
- 萃取与成文阶段应据此对候选过滤：偏「手册/功能说明/规章」的笔记降权或排除，偏「分析/讨论/见解/踩坑」的优先。

### 12.4 生成前先由人选题

`compose` 默认进入**交互选题**：列出来自 Phase 2 高分笔记的候选主题（topic + 评分 + 来源），由用户选定一个方向，再就该方向成文。这样保证「一篇一主题」，也把选择权交给作者本人。

### 12.5 文风范例（公司内部博客）

以下为对齐用的范例（同事既有博客，单主题、实事求是、含真实代码/图示/反思）：

- 《TDengine 查询备份的隐形陷阱：数据一致性挑战》——问题分析型；
- 《Agent Skills in Action》——概念梳理 / 观点型；
- 《加速 Rust 编译：以 taosX 为例》——实践经验型（按效果标注 ★、坦诚记录哪些不实用）。

> 共同点：单一主题、第一人称、有动机有反思、给出可复现的命令/代码、必要时配图与参考链接。生成 prompt 应据此引导文风。
