"""ClaudeCollector 测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_session_miner.collectors.claude import ClaudeCollector, _flatten_content


@pytest.fixture
def claude_sample(tmp_path: Path) -> Path:
    path = tmp_path / "test_session.jsonl"
    records = [
        {"type": "mode", "mode": "normal", "sessionId": "sess-1"},
        {
            "type": "user",
            "uuid": "u1",
            "parentUuid": None,
            "sessionId": "sess-1",
            "timestamp": "2026-06-15T10:00:00.000Z",
            "cwd": "/Users/yangzy/workspace/ai-session-miner",
            "message": {"role": "user", "content": "hello"},
        },
        {
            "type": "assistant",
            "uuid": "a1",
            "parentUuid": "u1",
            "sessionId": "sess-1",
            "timestamp": "2026-06-15T10:00:01.000Z",
            "cwd": "/Users/yangzy/workspace/ai-session-miner",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "hi there"},
                    {"type": "tool_use", "name": "Read", "input": {"path": "README.md"}},
                ],
            },
        },
        {
            "type": "user",
            "uuid": "u2",
            "parentUuid": "a1",
            "sessionId": "sess-1",
            "timestamp": "2026-06-15T10:00:02.000Z",
            "cwd": "/Users/yangzy/workspace/ai-session-miner",
            "message": {"role": "user", "content": [{"type": "text", "text": "thanks"}]},
        },
    ]
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
    return path


def test_flatten_content_string() -> None:
    assert _flatten_content("hello") == "hello"


def test_flatten_content_list() -> None:
    out = _flatten_content([{"type": "text", "text": "hi"}, {"type": "image"}])
    assert "hi" in out
    assert "[图片]" in out


def test_flatten_content_tool_use() -> None:
    out = _flatten_content([{"type": "tool_use", "name": "Read", "input": {"path": "x.md"}}])
    assert "Read" in out
    assert "x.md" in out


def test_parse_claude_session(claude_sample: Path) -> None:
    collector = ClaudeCollector(home=claude_sample.parent.parent)
    session = collector.parse(claude_sample)
    assert session is not None
    assert session.tool == "claude"
    assert session.session_id == "test_session"
    assert session.project == "/Users/yangzy/workspace/ai-session-miner"
    assert len(session.turns) == 3

    # 验证 parent_uuid 链
    assert session.turns[0].parent_uuid is None
    assert session.turns[1].parent_uuid == "u1"
    assert session.turns[2].parent_uuid == "a1"

    # 验证文本视图
    assert session.turns[0].text == "hello"
    assert "hi there" in session.turns[1].text
    assert "Read" in session.turns[1].text
    assert session.turns[2].text == "thanks"


def test_parse_ignores_sidechain(claude_sample: Path) -> None:
    # 在 sample 后追加一条 sidechain 记录
    with claude_sample.open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "type": "assistant",
                    "uuid": "s1",
                    "parentUuid": "u1",
                    "isSidechain": True,
                    "sessionId": "sess-1",
                    "timestamp": "2026-06-15T10:00:03.000Z",
                    "message": {"role": "assistant", "content": "sidechain"},
                }
            )
            + "\n"
        )

    collector = ClaudeCollector(home=claude_sample.parent.parent)
    session = collector.parse(claude_sample)
    assert session is not None
    assert len(session.turns) == 3
