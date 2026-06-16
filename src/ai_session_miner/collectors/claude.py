"""Claude Code CLI 采集器。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import CONFIG
from ..models import Session, Turn
from .base import BaseCollector, iter_jsonl


def _flatten_content(content: str | list[dict[str, Any]] | None) -> str:
    """把 Claude message.content 扁平化为可读文本。"""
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
        elif block_type == "thinking":
            thinking = block.get("thinking", "")
            if thinking:
                parts.append(f"[思考: {thinking}]")
        elif block_type == "tool_use":
            name = block.get("name", "unknown")
            input_data = block.get("input", {})
            summary = str(input_data)[:200]
            parts.append(f"[调用工具 {name}: {summary}]")
        elif block_type == "tool_result":
            result_content = block.get("content", "")
            if isinstance(result_content, list):
                result_content = _flatten_content(result_content)
            elif not isinstance(result_content, str):
                result_content = str(result_content)
            is_error = block.get("is_error", False)
            prefix = "[工具结果(错误)]" if is_error else "[工具结果]"
            parts.append(f"{prefix} {result_content[:500]}")
        elif block_type == "image":
            parts.append("[图片]")
        else:
            # 未知 block 类型，保留类型信息
            parts.append(f"[{block_type}: {str(block)[:200]}]")

    return "\n".join(parts)


class ClaudeCollector(BaseCollector):
    """Claude Code CLI 采集器。"""

    tool = "claude"

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or CONFIG.claude_home

    def discover(self, since: datetime) -> list[Path]:
        projects_dir = self.home / "projects"
        if not projects_dir.exists():
            return []
        files: list[Path] = []
        for project_dir in projects_dir.iterdir():
            if not project_dir.is_dir():
                continue
            for item in project_dir.iterdir():
                if item.is_file() and item.suffix == ".jsonl":
                    if datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc) >= since:
                        files.append(item)
        return sorted(files)

    def parse(self, source: Path) -> Session | None:
        records = iter_jsonl(source)
        if not records:
            return None

        # 过滤出主链对话记录（忽略 sidechain / 子 agent）
        dialogue_records: list[dict[str, Any]] = []
        for rec in records:
            if rec.get("isSidechain"):
                continue
            rec_type = rec.get("type")
            if rec_type not in ("user", "assistant"):
                continue
            message = rec.get("message", {})
            if not message or not isinstance(message, dict):
                continue
            role = message.get("role")
            if role not in ("user", "assistant", "system", "tool"):
                continue
            dialogue_records.append(rec)

        if not dialogue_records:
            return None

        # 用 parentUuid 建链，按 parentUuid 排序还原顺序
        # 简单策略：以首条 parentUuid 为 null 或第一条记录作为起点，然后按 parentUuid 串接
        uuid_to_rec: dict[str, dict[str, Any]] = {}
        for rec in dialogue_records:
            uuid = rec.get("uuid")
            if uuid:
                uuid_to_rec[uuid] = rec

        # 建 parentUuid -> 子节点索引，把链式查找从 O(n²) 降到 O(n)
        parent_to_child: dict[str, dict[str, Any]] = {}
        for rec in dialogue_records:
            parent = rec.get("parentUuid")
            if parent:
                # Claude 当前是单链，若存在多子节点保留第一条即可
                parent_to_child.setdefault(parent, rec)

        # 找起点：parentUuid 不在 uuid_to_rec 中，或为空
        start: dict[str, Any] | None = None
        for rec in dialogue_records:
            parent = rec.get("parentUuid")
            if not parent or parent not in uuid_to_rec:
                start = rec
                break
        if start is None:
            start = dialogue_records[0]

        # 按 parentUuid 链式排序
        ordered: list[dict[str, Any]] = []
        current: dict[str, Any] | None = start
        visited: set[str] = set()
        while current and current.get("uuid") not in visited:
            visited.add(current.get("uuid"))
            ordered.append(current)
            next_uuid = current.get("uuid")
            current = parent_to_child.get(next_uuid)

        # 如果链式排序结果比原记录少很多，回退到原顺序（容错）
        if len(ordered) < len(dialogue_records) * 0.5:
            ordered = dialogue_records

        turns: list[Turn] = []
        created_at: datetime | None = None
        for rec in ordered:
            message = rec.get("message", {})
            if not isinstance(message, dict):
                continue
            role = message.get("role", "assistant")
            if role not in ("user", "assistant", "system", "tool"):
                role = "assistant"

            content = message.get("content")
            text = _flatten_content(content)

            # timestamp
            ts_str = rec.get("timestamp")
            ts: datetime | None = None
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    ts = None
            if ts and created_at is None:
                created_at = ts

            # tokens
            usage = message.get("usage", {})
            tokens: int | None = None
            if isinstance(usage, dict):
                tokens = usage.get("output_tokens") or usage.get("input_tokens")
                if tokens is None:
                    tokens = usage.get("total_tokens")

            turns.append(
                Turn(
                    role=role,
                    text=text,
                    raw=rec,
                    timestamp=ts,
                    parent_uuid=rec.get("parentUuid"),
                    tokens=tokens,
                )
            )

        if created_at is None:
            created_at = datetime.now(tz=timezone.utc)

        project = self._extract_project(source, ordered)
        session_id = source.stem

        return Session(
            session_id=session_id,
            tool="claude",
            project=project,
            created_at=created_at,
            turns=turns,
            source_path=str(source),
            snapshot_at=datetime.now(tz=timezone.utc),
        )

    def _extract_project(self, source: Path, records: list[dict[str, Any]]) -> str:
        """提取项目标识：优先 cwd，其次目录名。"""
        for rec in records:
            cwd = rec.get("cwd")
            if cwd:
                return str(cwd)
        return source.parent.name
