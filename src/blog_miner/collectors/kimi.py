"""Kimi Code CLI 采集器。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import CONFIG
from ..models import Session, Turn
from .base import BaseCollector, iter_jsonl


def _ms_to_datetime(ms: int | float | None) -> datetime | None:
    """把毫秒 epoch 转为 UTC datetime。"""
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (ValueError, TypeError, OSError):
        return None


def _flatten_content(content: str | list[dict[str, Any]] | None) -> str:
    """把 Kimi message.content 扁平化为可读文本。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content

    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if block_type == "text":
            text = block.get("text", "")
            if text:
                parts.append(text)
        elif block_type == "image":
            parts.append("[图片]")
        else:
            parts.append(f"[{block_type}: {str(block)[:200]}]")
    return "\n".join(parts)


def _extract_tool_calls(tool_calls: list[dict[str, Any]]) -> str:
    """把 toolCalls 渲染为文本摘要。"""
    if not tool_calls:
        return ""
    parts: list[str] = []
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        name = tc.get("name", "unknown")
        args = tc.get("arguments", tc.get("input", {}))
        parts.append(f"[调用工具 {name}: {str(args)[:200]}]")
    return "\n".join(parts)


class KimiCollector(BaseCollector):
    """Kimi Code CLI 采集器。"""

    tool = "kimi"

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or CONFIG.kimi_home

    def discover(self, since: datetime) -> list[Path]:
        sessions_dir = self.home / "sessions"
        if not sessions_dir.exists():
            return []
        files: list[Path] = []
        for workdir_dir in sessions_dir.iterdir():
            if not workdir_dir.is_dir():
                continue
            for session_dir in workdir_dir.iterdir():
                wire = session_dir / "agents" / "main" / "wire.jsonl"
                if wire.exists() and datetime.fromtimestamp(wire.stat().st_mtime, tz=timezone.utc) >= since:
                    files.append(wire)
        return sorted(files)

    def parse(self, source: Path) -> Session | None:
        records = iter_jsonl(source)
        if not records:
            return None

        session_id = source.parents[2].name  # session_<uuid>
        workdir_key = source.parents[3].name

        # 读取 state.json 获取 workDir / title
        state_path = source.parents[2] / "state.json"
        project = self._read_workdir(state_path) or workdir_key

        created_at: datetime | None = None
        turns: list[Turn] = []
        # 非对话事件：工具调用序列（loop_event）与压缩事件。
        # 这些是技能挖掘（README 第 11 节）的核心原料，必须随快照固化，
        # 不能依赖事后重读可能已被 compact 的源文件。
        events: list[dict[str, Any]] = []

        for rec in records:
            rec_type = rec.get("type")

            # 取会话创建时间
            if rec_type == "metadata" and created_at is None:
                created_at = _ms_to_datetime(rec.get("created_at"))

            # 保留工具调用序列与压缩事件（tool.call / tool.result / step.* / summary）
            if rec_type in ("context.append_loop_event", "context.apply_compaction"):
                events.append(rec)
                continue

            if rec_type != "context.append_message":
                continue

            time_ms = rec.get("time")
            ts = _ms_to_datetime(time_ms)

            message = rec.get("message", {})
            if not isinstance(message, dict):
                continue

            role = message.get("role", "user")
            if role not in ("user", "assistant", "system", "tool"):
                role = "user"

            content = message.get("content")
            text = _flatten_content(content)

            tool_calls = message.get("toolCalls", [])
            if tool_calls:
                tool_text = _extract_tool_calls(tool_calls)
                if tool_text:
                    text = f"{text}\n{tool_text}".strip()

            if ts and created_at is None:
                created_at = ts

            turns.append(
                Turn(
                    role=role,
                    text=text,
                    raw=rec,
                    timestamp=ts,
                    parent_uuid=None,
                    tokens=None,
                )
            )

        if not turns:
            return None

        if created_at is None:
            created_at = datetime.now(tz=timezone.utc)

        return Session(
            session_id=session_id,
            tool="kimi",
            project=project,
            created_at=created_at,
            turns=turns,
            source_path=str(source),
            snapshot_at=datetime.now(tz=timezone.utc),
            events=events,
        )

    def _read_workdir(self, state_path: Path) -> str | None:
        if not state_path.exists():
            return None
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            return data.get("workDir") or data.get("cwd")
        except (json.JSONDecodeError, OSError):
            return None
