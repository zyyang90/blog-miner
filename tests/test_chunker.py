"""Chunker 测试。"""

from __future__ import annotations

from datetime import datetime, timezone

from ai_session_miner.extractor.chunker import chunk_session, estimate_tokens
from ai_session_miner.models import Session, Turn


def _make_session(turns: list[str]) -> Session:
    return Session(
        session_id="test-session",
        tool="claude",
        project="/test",
        created_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        turns=[Turn(role="user" if i % 2 == 0 else "assistant", text=t) for i, t in enumerate(turns)],
        source_path="/test.jsonl",
        snapshot_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )


def test_small_session_single_chunk() -> None:
    session = _make_session(["hello", "hi there"])
    chunks = chunk_session(session, token_budget=1000, chunk_size=500)
    assert len(chunks) == 1
    assert len(chunks[0].turns) == 2


def test_large_session_splits_at_turn_boundary() -> None:
    # 每条 turn 约 500 tokens，budget 800，应切成多段
    long_text = "word " * 2000  # ~2000 chars ~= 500 tokens
    turns = [f"Turn {i}: {long_text}" for i in range(6)]
    session = _make_session(turns)
    chunks = chunk_session(session, token_budget=1000, chunk_size=500)
    assert len(chunks) > 1
    # 总 turn 数守恒
    assert sum(len(c.turns) for c in chunks) == 6
    # 没有空 chunk
    assert all(c.turns for c in chunks)


def test_no_single_turn_split() -> None:
    # 一条超大 turn 不应被切断，而是单独成段
    huge_turn = "x" * 10000
    normal_turns = ["a", "b"]
    session = _make_session([normal_turns[0], huge_turn, normal_turns[1]])
    chunks = chunk_session(session, token_budget=500, chunk_size=500)
    # 超大 turn 单独一段
    assert any(len(c.turns) == 1 and c.turns[0].text == huge_turn for c in chunks)
    # 总 turn 数守恒
    assert sum(len(c.turns) for c in chunks) == 3


def test_estimate_tokens_positive() -> None:
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("a" * 400) == 100


def test_estimate_tokens_cjk() -> None:
    """中文应按约 1.5 chars/token 估算，而非统一除以 4。"""
    text = "这是一个中文句子用于测试"
    # 12 个汉字，按 1.5 chars/token 估算为 8；按除以 4 估算为 3
    assert estimate_tokens(text) == 8
    assert estimate_tokens(text) > len(text) // 4

    # 长中文文本不应被严重低估
    long_chinese = "中文测试" * 100  # 400 chars
    assert estimate_tokens(long_chinese) >= 100  # 除以 4 会得到 100，CJK 应更高
