"""Prefilter 测试。"""

from __future__ import annotations

from datetime import datetime, timezone

from ai_session_miner.extractor.prefilter import score_session
from ai_session_miner.models import Session, Turn


def _make_session(turns_text: list[str]) -> Session:
    return Session(
        session_id="test-session",
        tool="claude",
        project="/test",
        created_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        turns=[Turn(role="user" if i % 2 == 0 else "assistant", text=t) for i, t in enumerate(turns_text)],
        source_path="/test.jsonl",
        snapshot_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )


def test_code_and_error_session_is_candidate() -> None:
    texts = [
        "I got an error when running the tests.",
        "Let's look at the traceback. `diff --git a/foo.py b/foo.py` shows the fix.",
        "I added `def solve(): pass` and now it works.",
        "Fixed, tests are green now.",
    ]
    session = _make_session(texts)
    result = score_session(session, min_score=30.0)
    assert result.is_candidate
    assert result.score >= 30.0
    assert any("code" in r.lower() for r in result.reasons)
    assert any("error" in r.lower() for r in result.reasons)


def test_short_trivial_session_is_not_candidate() -> None:
    texts = ["hi", "hello"]
    session = _make_session(texts)
    result = score_session(session, min_score=30.0)
    assert not result.is_candidate
    assert result.score < 30.0


def test_reasons_include_signals() -> None:
    texts = ["Error: something failed", "Fixed by editing main.py"]
    session = _make_session(texts)
    result = score_session(session, min_score=0.0)
    assert any("error" in r.lower() for r in result.reasons)
    assert any("resolution" in r.lower() for r in result.reasons)


def test_score_clamped_to_100() -> None:
    # 堆砌所有加分信号，确保不超过 100
    texts = [
        "Error: Traceback failed panic",
        "diff --git a/main.py b/main.py\n@@ -1,2 +1,3 @@\n+def fix():",
        "Fixed works now tests passed green",
        "Also check config.yaml and README.md",
        "More context to reach reasonable length. " * 50,
    ]
    session = _make_session(texts)
    result = score_session(session, min_score=0.0)
    assert result.score <= 100.0
