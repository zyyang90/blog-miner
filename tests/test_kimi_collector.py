"""KimiCollector 测试。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_session_miner.collectors.kimi import KimiCollector, _flatten_content, _ms_to_datetime


@pytest.fixture
def kimi_session_dir(tmp_path: Path) -> Path:
    """构造 ~/.kimi-code/sessions/<workDirKey>/session_<id>/agents/main/wire.jsonl"""
    session_dir = tmp_path / "sessions" / "wd_ai-session-miner_xxx" / "session_test-id"
    main_dir = session_dir / "agents" / "main"
    main_dir.mkdir(parents=True)

    records = [
        {"type": "metadata", "protocol_version": "1.4", "created_at": 1781573425757},
        {
            "type": "config.update",
            "profileName": "agent",
            "systemPrompt": "You are Kimi...",
            "time": 1781573425757,
        },
        {
            "type": "context.append_message",
            "time": 1781574503901,
            "message": {
                "role": "user",
                "content": [{"type": "text", "text": "hello"}],
                "toolCalls": [],
                "origin": {"kind": "user"},
            },
        },
        {
            "type": "context.append_message",
            "time": 1781574504001,
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "hi there"}],
                "toolCalls": [],
                "origin": {"kind": "assistant"},
            },
        },
        {
            "type": "context.append_loop_event",
            "time": 1781574504002,
            "event": {"type": "step.begin", "uuid": "...", "turnId": "0", "step": 1},
        },
        {
            "type": "context.append_loop_event",
            "time": 1781574504003,
            "event": {
                "type": "tool.call",
                "name": "Glob",
                "args": {"pattern": "src/**/*.py"},
                "toolCallId": "tool_abc",
            },
        },
        {
            "type": "context.apply_compaction",
            "time": 1781574504004,
            "summary": "前文摘要",
            "tokensBefore": 1000,
            "tokensAfter": 200,
        },
    ]
    wire = main_dir / "wire.jsonl"
    with wire.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")

    # state.json
    state = session_dir / "state.json"
    state.write_text(json.dumps({"workDir": "/Users/yangzy/workspace/ai-session-miner"}), encoding="utf-8")

    return session_dir


def test_ms_to_datetime() -> None:
    dt = _ms_to_datetime(1781574503901)
    assert dt is not None
    assert dt.year == 2026


def test_flatten_content_string() -> None:
    assert _flatten_content("hello") == "hello"


def test_flatten_content_list() -> None:
    out = _flatten_content([{"type": "text", "text": "hi"}, {"type": "image"}])
    assert "hi" in out
    assert "[图片]" in out


def test_parse_kimi_session(kimi_session_dir: Path) -> None:
    # 传入 sessions 根目录（fixture 在 tmp_path/sessions/... 下，home 是 tmp_path）
    home = kimi_session_dir.parents[2]
    collector = KimiCollector(home=home)

    # discover 应该找到 wire.jsonl
    wire_path = kimi_session_dir / "agents" / "main" / "wire.jsonl"
    discovered = collector.discover(datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert wire_path in discovered

    session = collector.parse(wire_path)
    assert session is not None
    assert session.tool == "kimi"
    assert session.session_id == "session_test-id"
    assert session.project == "/Users/yangzy/workspace/ai-session-miner"
    assert len(session.turns) == 2
    assert session.turns[0].role == "user"
    assert session.turns[0].text == "hello"
    assert session.turns[1].role == "assistant"
    assert session.turns[1].text == "hi there"


def test_parse_preserves_tool_events(kimi_session_dir: Path) -> None:
    """技能挖掘所需：loop_event（工具调用序列）与 compaction 必须保留进 events。"""
    home = kimi_session_dir.parents[2]
    collector = KimiCollector(home=home)
    wire_path = kimi_session_dir / "agents" / "main" / "wire.jsonl"
    session = collector.parse(wire_path)
    assert session is not None

    # loop_event 与 apply_compaction 都进 events，不进对话主链（turns 仍为 2）
    assert len(session.turns) == 2
    event_types = [ev.get("type") for ev in session.events]
    assert "context.append_loop_event" in event_types
    assert "context.apply_compaction" in event_types

    # 关键：工具调用（名字 + 参数）确实被保留，否则技能挖掘无原料
    tool_calls = [
        ev["event"]
        for ev in session.events
        if ev.get("type") == "context.append_loop_event"
        and isinstance(ev.get("event"), dict)
        and ev["event"].get("type") == "tool.call"
    ]
    assert len(tool_calls) == 1
    assert tool_calls[0]["name"] == "Glob"
    assert tool_calls[0]["args"]["pattern"] == "src/**/*.py"


def test_parse_kimi_without_state(kimi_session_dir: Path) -> None:
    # 删除 state.json，应回退到 workdir_key
    (kimi_session_dir / "state.json").unlink()
    home = kimi_session_dir.parents[2]
    collector = KimiCollector(home=home)
    wire_path = kimi_session_dir / "agents" / "main" / "wire.jsonl"
    session = collector.parse(wire_path)
    assert session is not None
    assert session.project == "wd_ai-session-miner_xxx"
