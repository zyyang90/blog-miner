"""选题：交互选题 / 非交互直选（--note / --topic）/ --list 只列。"""

from __future__ import annotations

import sys
from collections.abc import Callable

from .candidates import BlogCandidate


def format_candidate_line(
    idx: int, c: BlogCandidate, created_at: str | None = None
) -> str:
    """格式化一行候选展示。"""
    tags = " ".join(f"#{t}" for t in c.note.tags) if c.note.tags else ""
    date = f"  {created_at[:10]}" if created_at else ""
    sid = c.note.session_id[:8]
    return f"[{idx}] ({c.score}/5) {c.note.topic}  {c.note.tool}/{sid}{date}  {tags}".rstrip()


def list_candidates(
    candidates: list[BlogCandidate],
    created_at_map: dict[str, str] | None = None,
) -> None:
    """打印候选列表（--list）。"""
    created_at_map = created_at_map or {}
    if not candidates:
        print("（暂无符合条件的候选主题。可降低 --min-score，或先 extract 萃取更多会话。）")
        return
    for i, c in enumerate(candidates, 1):
        ca = created_at_map.get(c.note.session_id)
        print(format_candidate_line(i, c, ca))


def select_interactive(
    candidates: list[BlogCandidate],
    input_fn: Callable[[str], str] = input,
    out: Callable[[str], None] = print,
    interactive: bool | None = None,
) -> BlogCandidate | None:
    """交互选题。非 TTY / 退出 / 无效输入时安全返回 None。"""
    if not candidates:
        out("（暂无候选主题）")
        return None
    for i, c in enumerate(candidates, 1):
        out(format_candidate_line(i, c))
    is_inter = interactive if interactive is not None else sys.stdin.isatty()
    if not is_inter:
        out("（非交互环境，未自动选择；请用 --note / --topic 指定）")
        return None
    try:
        raw = input_fn("请输入要写的主题编号（q 退出）：").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if raw.lower() in ("q", "quit", "exit"):
        return None
    try:
        idx = int(raw)
    except ValueError:
        out(f"无效输入：{raw!r}")
        return None
    if not (1 <= idx <= len(candidates)):
        out(f"编号超出范围：{idx}")
        return None
    return candidates[idx - 1]


def select_by_note(
    candidates: list[BlogCandidate], session_id: str
) -> BlogCandidate | None:
    """按 session_id 精确匹配。"""
    for c in candidates:
        if c.note.session_id == session_id:
            return c
    return None


def select_by_topic(
    candidates: list[BlogCandidate], keyword: str
) -> BlogCandidate | None:
    """按主题/标签关键词模糊匹配，取第一个命中。"""
    kw = keyword.lower()
    for c in candidates:
        hay = (c.note.topic + " " + " ".join(c.note.tags)).lower()
        if kw in hay:
            return c
    return None
