"""Exporter 测试。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_session_miner.exporter import export_notes
from ai_session_miner.models import ExtractedNote


def _make_note(session_id: str, worthiness: int, tool: str = "claude") -> ExtractedNote:
    return ExtractedNote(
        session_id=session_id,
        tool=tool,  # type: ignore[arg-type]
        project="/test",
        content_hash="abc",
        topic=f"Topic {session_id}",
        problem="A problem",
        key_insights="Some insights",
        key_code="print('hello')",
        pitfalls="Be careful",
        blog_worthiness=worthiness,
        tags=["tag1", "tag2"],
        model="mock",
        prefilter_score=50.0,
        extracted_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )


@pytest.fixture
def notes() -> list[ExtractedNote]:
    return [
        _make_note("s1", 5),
        _make_note("s2", 3),
        _make_note("s3", 2),
    ]


def test_export_markdown(tmp_path: Path, notes: list[ExtractedNote]) -> None:
    out = tmp_path / "notes.md"
    export_notes(notes, out, fmt="md")
    text = out.read_text(encoding="utf-8")
    assert "# Extracted Notes" in text
    assert "Topic s1" in text
    assert "print('hello')" in text
    assert "Be careful" in text


def test_export_json(tmp_path: Path, notes: list[ExtractedNote]) -> None:
    out = tmp_path / "notes.json"
    export_notes(notes, out, fmt="json")
    import json

    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data) == 3
    assert data[0]["session_id"] == "s1"
    assert data[0]["blog_worthiness"] == 5


def test_export_unsupported_format(tmp_path: Path, notes: list[ExtractedNote]) -> None:
    out = tmp_path / "notes.txt"
    with pytest.raises(ValueError):
        export_notes(notes, out, fmt="txt")  # type: ignore[arg-type]
