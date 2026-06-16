# Phase 3 实现计划：博客生成（Composer）

> 面向实现者（AI agent / 开发者）的指导文档。
> 前置阅读：`README.md`（第 6 节 Phase 3、**第 12 节 博客内容要求与范例**）、`docs/phase2_plan.md`、`docs/phase2_completion.md`。
> 前置状态：Phase 2 已完成——`extracted_notes` 表中已有结构化笔记（含 `topic/problem/key_insights/key_code/pitfalls`、`blog_worthiness` 1–5、`tags`），全部已脱敏。
> 预计工期：2–3 天。

## 0. 目标与范围

把 Phase 2 的结构化笔记，经**人工选题**后，就**单一主题**用 LLM 写成一篇符合公司文风（实事求是、分析/讨论/见解）的博客 Markdown 草稿，落到本地 `drafts/`，供人工润色后走 Phase 4 发布。

完成标准一句话：`uv run ai-session-miner compose` 列出候选主题 → 用户选定一个 → 生成一篇**单主题**、对齐第 12 节文风的 Markdown 草稿，且**送 LLM 前经脱敏自检**。

### 范围内
- 候选主题列举 + **交互选题**（核心）
- 内容导向过滤（排除「工作输出型」内容，见第 12 节）
- 单主题成文（LLM 撰写，Jinja2 提供骨架/产物组织）
- CLI 子命令 `compose`
- 草稿落 `drafts/`（gitignore）

### 范围外（不要做）
- 飞书发布 / 格式转换（Phase 4）
- 按周/多主题拼盘（**已废弃**：本阶段一篇只写一个主题）
- 重新采集 / 重新萃取（复用 Phase 1/2）
- 技能挖掘（Phase 6）

---

## 1. 与旧版计划的关键差异（务必注意）

本计划**取代**了早期「按周聚合多主题」的设想。变化点：

| 旧设想（作废） | 新要求 |
| -------------- | ------ |
| 按 ISO 周把多条笔记拼成一篇周报 | **一篇博客只写一个主题** |
| 纯 Jinja2 模板拼装为主 | **生成前先由人选题**；成文以 **LLM 撰写**为主（参考博客是叙事性长文，纯模板拼不出） |
| 全自动批量出稿 | **交互选题**：人选方向，机器成文 |
| 无内容导向约束 | 落实第 12 节：**实事求是**，排除手册/功能介绍/规章等「工作输出型」内容，不搬运 |

---

## 2. 决策基线

| 决策点 | 选择 | 说明 |
| ------ | ---- | ---- |
| 主题粒度 | **一篇一主题** | 默认「一条高分笔记 → 一篇博客」；可选合并同 `tag` 的相关笔记作为同一主题的素材。 |
| 选题方式 | **交互选题**（默认） | 列候选（topic + 评分 + 来源 + tags），用户输入编号选定；`--topic/--note` 可非交互直选；`--list` 只列不写。 |
| 成文方式 | **LLM 撰写 + 模板组织产物** | LLM 依笔记（必要时加会话 `turn.text`）写出 前言/正文/总结/参考；Jinja2 负责落盘骨架与元信息。 |
| 内容导向 | **实事求是 + 排除工作输出型** | 见第 5 节过滤与第 7 节 prompt。 |
| 产物 | **本地 Markdown 草稿**，落 `drafts/` | 人工润色后再发布。 |

---

## 3. 交付物（目标文件树）

```
src/ai_session_miner/
├── composer/
│   ├── __init__.py
│   ├── candidates.py       # 候选主题列举 + 内容导向过滤 + 排序
│   ├── select.py           # 交互选题（CLI 输入）/ 非交互直选
│   ├── compose.py          # 编排：选定主题 -> LLM 成文 -> 落盘
│   ├── prompts.py          # 博客撰写 prompt（文风/结构/导向）
│   └── templates/
│       └── blog.md.j2      # 草稿骨架（标题/正文占位/来源脚注）
├── storage.py              # + iter_notes 已有；如需来源日期见第 8 节
├── config.py               # + compose 默认（评分门槛、drafts 目录）
└── __main__.py             # + compose 子命令
tests/
├── test_candidates.py      # 必须：选材门槛、内容导向过滤、排序
└── test_compose.py         # 必须：mock LLM，成文结构 + 脱敏拦截 + 选题逻辑
```

新增依赖：`jinja2>=3`。LLM 复用 `extractor/llm.py` 的 `LLMClient`；脱敏复用 `anonymizer`；不重造。

---

## 4. 数据流

```
extracted_notes (Phase 2, 已脱敏, 带 blog_worthiness/tags)
        ↓  storage.iter_notes(min_worthiness=阈值)
[候选过滤]   ← 评分门槛 + 内容导向过滤（排除手册/功能/规章型）
        ↓
[列出候选]   ← topic | 评分 | tool/session | tags（+ 可选来源日期）
        ↓
[交互选题]   ← 用户输入编号选定一个方向（或 --topic/--note 直选）
        ↓
[组织素材]   ← 取选定笔记（可选：合并同 tag 相关笔记的字段；可选附会话 turn.text）
        ↓
[assert_clean] ← 送 LLM 前对拼装素材做脱敏自检，残留即中止该篇
        ↓
[LLM 成文]   ← 单主题，前言/正文/总结/参考，实事求是文风
        ↓
[Jinja2 落盘] ← drafts/<slug>.md（含来源脚注，便于人工核对）
```

---

## 5. 候选与内容导向过滤（`composer/candidates.py`）

```python
class BlogCandidate(BaseModel):
    note: ExtractedNote
    score: int            # = note.blog_worthiness
    reasons: list[str]    # 入选/排除说明，便于调参
```

选材规则：
1. **评分门槛**：`blog_worthiness >= 阈值`（默认 3，可配）。
2. **内容导向过滤（落实第 12 节）**：排除「属于本职工作输出」的题材——用户手册、功能介绍、用户案例、规章制度等。实现用**廉价规则**即可（无需 LLM）：
   - 命中排除词（`用户手册`/`使用手册`/`功能介绍`/`user manual`/`规章`/`release note`/`changelog` 等，可配）→ 排除或降权；
   - 偏「分析/讨论/见解/踩坑/方案」的（`problem`/`pitfalls` 非空、含「为什么/原因/权衡/对比」等）→ 优先。
   - **最终把关交给人**：候选列表展示足够信息，由作者选题时人工剔除不合适的（人是导向的最终裁判）。
3. **排序**：按 `blog_worthiness` 降序，同分按 `prefilter_score` 兜底；可选展示来源日期辅助判断新鲜度。

> 不必追求过滤完美——它只是把明显不该写的挡掉、把好素材顶上来；真正的选择权在交互选题那一步。

---

## 6. 交互选题（`composer/select.py`）

- 默认（无 `--topic/--note`）：打印编号候选列表，例如
  ```
  [1] (5/5) 查询备份的数据一致性挑战        claude/xxxx   #数据库 #一致性
  [2] (4/5) 加速 Rust 编译的若干手段        kimi/yyyy     #rust #构建
  [3] (3/5) ...
  请输入要写的主题编号（q 退出）：
  ```
  读 stdin，校验输入，返回选定的候选。
- `--topic <关键词>` / `--note <session_id>`：非交互直选（便于脚本/重跑）。
- `--list`：只列候选不成文（看看有哪些可写的）。
- 交互读取要兼容非 TTY（无输入时给出提示并安全退出，便于测试与 CI）。

---

## 7. 成文（`composer/compose.py` + `prompts.py` + `templates/blog.md.j2`）

**LLM 撰写**（复用 `LLMClient`）：
- 输入素材：选定笔记的 `topic/problem/key_insights/key_code/pitfalls/tags`；**可选**附该会话的 `turn.text`（已脱敏）增强细节——附之前同样 `assert_clean`。
- **送 LLM 前必 `assert_clean`**（复用 anonymizer + 词典），残留即中止该篇并告警，不裸发。
- prompt 要求（对齐 README 第 12 节）：
  - **单一主题**，结构：`前言（动机/问题）→ 分析或方法（正文，含关键代码/命令、踩坑、取舍）→ 总结（收获 + 仍待探索）→ 参考`；
  - **第一人称、实事求是**：如实写哪些有效/哪些没搞懂/哪些待研究（参考博客《加速 Rust 编译》对效果标 ★、坦诚记录的风格）；
  - **不要写成手册/功能说明/规章**，要写分析、讨论、见解；
  - **不要编造**：只基于素材写，缺的不要硬补；不搬运外部整段内容。
  - 输出 Markdown 正文（非 JSON）。
- LLM 失败/解析异常：报错跳过该篇，不静默产出空草稿。

**Jinja2 落盘**（`blog.md.j2`）：把 LLM 正文 + 元信息（来源 `tool/session_id`、评分、生成时间、「待人工润色」声明）组织成最终 `.md`。保留**来源脚注**便于作者核对事实。

> 为什么成文用 LLM 而非纯模板：参考博客是有动机、有分析、有反思的叙事长文，纯字段拼接产不出这种质量。人负责选题与润色，LLM 负责把一个主题的素材组织成初稿。

---

## 8. 关于「来源日期」（轻量需要）

候选列表展示来源日期、或将来按时间排序时，需要会话 `created_at`。`ExtractedNote` 没有该字段。**本阶段非强需**（不再按周聚合），如需：从 `storage` 按 `session_id` 取最新快照的 `Session.created_at` 即可，不必改 Phase 2 模型。

---

## 9. CLI（`__main__.py` 追加）

```
uv run ai-session-miner compose [--min-score S] [--tool claude|kimi|all]
                                [--list] [--topic KW | --note SESSION_ID]
                                [--with-session]      # 成文时附会话 turn.text 增强细节
                                [--out-dir drafts/]
```
- 默认：交互选题 → 成文一篇。
- `--list`：只列候选。
- `--topic/--note`：非交互直选。
- `--with-session`：把会话正文也喂给 LLM（更细，但更贵 + 更长，默认关闭）。
- 输出：写出的草稿路径 + 选用的素材来源。

---

## 10. 隐私与安全

1. 候选与成文输入均来自 Phase 1/2 **已脱敏**内容。
2. **送 LLM 前必 `assert_clean`**（含 `--with-session` 时对会话文本同样校验），残留即中止该篇，不裸发。
3. **只用 `turn.text`，绝不用 `turn.raw`、不用 `events`**（events 是技能挖掘原料，与博客无关，且体量大）。
4. `drafts/` 目录**加入 `.gitignore`**（与 `notes/`、`samples/` 同等对待）。
5. 草稿是「给人看的中间产物」，发布前由人工确认（Phase 4）。

---

## 11. 测试要求（`tests/`）

**不联网；LLM 全 mock。**
- `test_candidates.py`：
  - 低于评分门槛的笔记不进候选；
  - 命中排除词（手册/功能/规章）的被排除或降权；
  - 候选按评分降序。
- `test_compose.py`：
  - mock LLM 返回固定正文，验证落盘 Markdown 含标题/正文/来源脚注；
  - 非交互 `--note` 选定逻辑正确；
  - **脱敏拦截**：注入含公司域名/专有词的素材，断言 `assert_clean` 在调用 LLM 前拦截、未产出草稿；
  - 只用 `turn.text`，断言 `raw`/`events` 内容不出现在送 LLM 的素材里；
  - 非 TTY 下交互选题安全退出。

---

## 12. 验收标准（Definition of Done）

- [ ] `uv run ai-session-miner compose --list` 列出候选主题（评分/来源/tags）。
- [ ] 交互选题可用；`--topic/--note` 非交互直选可用。
- [ ] 生成的草稿是**单主题**、结构为 前言/正文/总结/参考、第一人称实事求是。
- [ ] 内容导向过滤生效：手册/功能/规章型素材不出现在候选（或明显降权）。
- [ ] 送 LLM 前 `assert_clean`；含敏感内容的素材被拦截、不产草稿。
- [ ] 只用 `turn.text`，无 `raw`/`events` 外泄。
- [ ] `drafts/` 已 gitignore。
- [ ] `pytest` 全绿且**不联网**；`ruff` clean。

---

## 13. 实现者须知（踩坑清单）

1. **一篇只写一个主题**——这是本阶段最核心的要求，不要回退成多主题拼盘。
2. **生成前先由人选题**：交互列候选 → 人选 → 成文；选择权在作者。
3. **落实内容导向**（README 第 12 节）：排除手册/功能/规章等工作输出型，不搬运；prompt 里要明确写实事求是、第一人称、有分析有反思。
4. **成文用 LLM、不要纯模板**：参考博客是叙事长文；模板只负责落盘骨架与来源脚注。
5. **送 LLM 前 `assert_clean`**，`--with-session` 时对会话文本一并校验；只用 `turn.text`。
6. **不要编造**：prompt 约束 LLM 只基于素材写，缺料不硬补；保留来源脚注便于人工核对。
7. **`drafts/` gitignore**，草稿不进仓库。
8. 复用既有件：`Storage`、`ExtractedNote`、`LLMClient`、`anonymizer.assert_clean`、`config.CONFIG`；不要重造。
9. 交互读取要兼容非 TTY，保证测试/CI 不卡住。
10. 不要蔓延到 Phase 4 飞书格式转换；本阶段产出本地 Markdown 草稿即止。
```
