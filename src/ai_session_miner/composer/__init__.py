"""Phase 3 博客成文（composer）：从萃取笔记经人工选题后，就单一主题用 LLM 写成博客草稿。"""

from .candidates import BlogCandidate, build_candidates
from .compose import compose_candidate
from .select import (
    format_candidate_line,
    list_candidates,
    select_by_note,
    select_by_topic,
    select_interactive,
)

__all__ = [
    "BlogCandidate",
    "build_candidates",
    "compose_candidate",
    "format_candidate_line",
    "list_candidates",
    "select_by_note",
    "select_by_topic",
    "select_interactive",
]
