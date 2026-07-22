"""候选主题：从萃取笔记中按门槛与内容导向过滤，并排序。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..models import ExtractedNote


class BlogCandidate(BaseModel):
    note: ExtractedNote
    score: int  # = note.blog_worthiness
    reasons: list[str] = Field(default_factory=list)  # 入选说明，便于调参


# 偏「分析/讨论/见解/踩坑」的优先信号词（落实 README 第 12 节的内容导向）
_INSIGHT_HINTS = (
    "为什么",
    "原因",
    "权衡",
    "对比",
    "踩坑",
    "坑",
    "原理",
    "分析",
    "取舍",
    "方案",
)


def _hit_exclude(note: ExtractedNote, exclude_terms: list[str]) -> str | None:
    """命中排除词（手册/功能/规章等工作输出型）则返回该词，否则 None。"""
    haystack = " ".join([note.topic, note.problem, note.key_insights]).lower()
    for term in exclude_terms:
        if term and term.lower() in haystack:
            return term
    return None


def build_candidates(
    notes: list[ExtractedNote],
    min_score: int,
    exclude_terms: list[str] | None = None,
) -> list[BlogCandidate]:
    """过滤 + 排序，返回候选列表。

    - 评分门槛：blog_worthiness < min_score 直接排除。
    - 内容导向：命中 exclude_terms（手册/功能/规章等）排除。
    - 排序：blog_worthiness 降序，同分按 prefilter_score 兜底。
    """
    exclude_terms = exclude_terms or []
    candidates: list[BlogCandidate] = []
    for note in notes:
        if note.blog_worthiness < min_score:
            continue
        if _hit_exclude(note, exclude_terms):
            continue
        reasons: list[str] = []
        blob = " ".join([note.problem, note.pitfalls, note.key_insights])
        if any(h in blob for h in _INSIGHT_HINTS):
            reasons.append("偏分析/踩坑/见解型")
        if note.pitfalls.strip():
            reasons.append("含踩坑点")
        if note.key_code.strip():
            reasons.append("含关键代码/命令")
        candidates.append(BlogCandidate(note=note, score=note.blog_worthiness, reasons=reasons))

    candidates.sort(key=lambda c: (c.score, c.note.prefilter_score), reverse=True)
    return candidates
