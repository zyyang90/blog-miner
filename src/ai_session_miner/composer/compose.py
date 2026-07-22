"""成文编排：选定候选 -> 组装素材 -> assert_clean -> LLM 成文 -> Jinja2 落盘。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Template

from ..anonymizer import ProprietaryTerms, assert_clean, desensitize_text
from ..extractor.llm import LLMClient, LLMError
from ..models import ExtractedNote, Session
from ..storage import Storage
from .candidates import BlogCandidate
from .prompts import COMPOSE_SYSTEM, render_compose_prompt

# 草稿骨架模板（Jinja2，autoescape 默认 False，正文原样输出）。
# body 作为变量值传入，不会被二次当模板解析，因此 LLM 输出中的花括号是安全的。
_DRAFT_TEMPLATE = """---
title: {{ title }}
source_tool: {{ tool }}
source_session: {{ session_id }}
blog_worthiness: {{ score }}
generated_at: {{ generated_at }}
status: 草稿，待人工润色
---

# {{ title }}

{{ body }}

---

> **来源**：{{ tool }} 会话 `{{ session_id }}`（萃取评分 {{ score }}/5）
> 本文由 ai-session-miner 基于该会话的萃取笔记自动生成草稿，事实请以原始会话为准；发布前请人工核对与润色。
"""


def _note_block(note: ExtractedNote) -> str:
    parts = [
        f"- 主题：{note.topic}",
        f"- 解决的问题：{note.problem}",
        f"- 关键思路：{note.key_insights}",
    ]
    if note.key_code.strip():
        parts.append(f"- 关键代码/命令：\n{note.key_code}")
    if note.pitfalls.strip():
        parts.append(f"- 踩坑点：\n{note.pitfalls}")
    if note.tags:
        parts.append(f"- 标签：{', '.join(note.tags)}")
    return "\n".join(parts)


def _session_text(session: Session, max_chars: int = 6000) -> str:
    """拼装会话的 turn.text 纯文本视图（截断保护）。只用 text，绝不用 raw/events。"""
    lines = [f"[{t.role}] {t.text}" for t in session.turns if t.text.strip()]
    text = "\n\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n...(截断)"
    return text


def _slugify(text: str) -> str:
    s = re.sub(r"[^\w一-龥\s-]", "", text).strip()
    s = re.sub(r"[\s_-]+", "-", s)
    return s[:60] or "untitled"


def compose_candidate(
    candidate: BlogCandidate,
    storage: Storage,
    llm: LLMClient,
    terms: ProprietaryTerms,
    out_dir: Path,
    with_session: bool = False,
    session_max_chars: int = 6000,
) -> Path:
    """就选定候选成文，落盘 drafts/<slug>.md，返回路径。

    - 送 LLM 前对拼装素材 assert_clean，残留即抛 SensitiveDataLeak（不裸发）。
    - LLM 返回空正文抛 LLMError，不产空草稿。
    """
    note = candidate.note
    note_block = _note_block(note)

    session_block = ""
    if with_session:
        session = storage.get_latest_session(note.tool, note.session_id)
        if session:
            session_block = _session_text(session, session_max_chars)

    # 送 LLM 前脱敏自检（含 --with-session 的会话文本）
    material = note_block + ("\n\n" + session_block if session_block else "")
    assert_clean(material, terms)

    prompt = render_compose_prompt(note_block, session_block)
    body = llm.complete_text(prompt, system=COMPOSE_SYSTEM).strip()
    # 防 LLM 从上下文脑补敏感词：对输出正文再脱敏 + 自检，残留即抛 SensitiveDataLeak
    body = desensitize_text(body, terms)
    assert_clean(body, terms)
    if not body:
        raise LLMError("LLM 返回空正文，跳过该篇")

    title = note.topic.strip() or "未命名主题"
    out_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
    content = Template(_DRAFT_TEMPLATE).render(
        title=title,
        body=body,
        tool=note.tool,
        session_id=note.session_id,
        score=candidate.score,
        generated_at=generated_at,
    )
    out_path = out_dir / f"{_slugify(title)}.md"
    out_path.write_text(content, encoding="utf-8")
    return out_path
