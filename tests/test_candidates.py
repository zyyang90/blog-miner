"""候选过滤与排序测试。"""

from __future__ import annotations

from datetime import datetime, timezone

from ai_session_miner.composer.candidates import build_candidates
from ai_session_miner.models import ExtractedNote


def _note(
    session_id: str,
    worthiness: int,
    topic: str = "某主题",
    problem: str = "某问题",
    insights: str = "某思路",
    pitfalls: str = "",
    key_code: str = "",
    tags: list[str] | None = None,
    prefilter: float = 10.0,
) -> ExtractedNote:
    return ExtractedNote(
        session_id=session_id,
        tool="claude",
        project="/x",
        content_hash="h" + session_id,
        topic=topic,
        problem=problem,
        key_insights=insights,
        key_code=key_code,
        pitfalls=pitfalls,
        blog_worthiness=worthiness,
        tags=tags or [],
        model="m",
        prefilter_score=prefilter,
        extracted_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
    )


def test_below_threshold_excluded() -> None:
    notes = [_note("s1", 2), _note("s2", 4)]
    cands = build_candidates(notes, min_score=3)
    assert [c.note.session_id for c in cands] == ["s2"]


def test_exclude_manual_topics() -> None:
    notes = [
        _note("s1", 5, topic="用户手册：某功能介绍"),
        _note("s2", 4, topic="某报错的分析与解决"),
    ]
    cands = build_candidates(
        notes, min_score=3, exclude_terms=["用户手册", "功能介绍", "release note"]
    )
    assert [c.note.session_id for c in cands] == ["s2"]


def test_sorted_by_worthiness_then_prefilter() -> None:
    notes = [
        _note("a", 4, prefilter=10),
        _note("b", 5, prefilter=1),
        _note("c", 4, prefilter=20),
    ]
    cands = build_candidates(notes, min_score=3)
    # 5 分的 b 第一；同 4 分按 prefilter 降序：c(20) > a(10)
    assert [c.note.session_id for c in cands] == ["b", "c", "a"]


def test_insight_reasons_attached() -> None:
    n = _note(
        "s1",
        4,
        problem="为什么会出现这个 bug，原因是 X",
        pitfalls="踩坑：Y",
        key_code="git x",
    )
    cands = build_candidates([n], min_score=3)
    assert len(cands) == 1
    assert cands[0].reasons  # 含入选理由
