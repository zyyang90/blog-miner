"""导出萃取笔记为 Markdown / JSON。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from .models import ExtractedNote


def _note_to_markdown(note: ExtractedNote) -> str:
    lines = [
        f"## {note.topic or 'Untitled'}",
        "",
        f"- **Session**: `{note.tool}/{note.session_id}`",
        f"- **Project**: {note.project}",
        f"- **Score**: {note.blog_worthiness}/5",
        f"- **Prefilter Score**: {note.prefilter_score:.1f}",
        f"- **Tags**: {', '.join(note.tags) if note.tags else '-'}",
        f"- **Model**: {note.model}",
        f"- **Extracted At**: {note.extracted_at.isoformat()}",
        "",
        "### Problem",
        "",
        note.problem or "_N/A_",
        "",
        "### Key Insights",
        "",
        note.key_insights or "_N/A_",
        "",
    ]
    if note.key_code:
        lines.extend([
            "### Key Code / Commands",
            "",
            "```",
            note.key_code,
            "```",
            "",
        ])
    if note.pitfalls:
        lines.extend([
            "### Pitfalls",
            "",
            note.pitfalls,
            "",
        ])
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def export_notes(
    notes: list[ExtractedNote],
    out_path: Path,
    fmt: Literal["md", "json"] = "md",
) -> Path:
    """把笔记导出为 Markdown 或 JSON 文件。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "md":
        header = [
            "# Extracted Notes",
            "",
            f"Generated at: {datetime.now(tz=timezone.utc).isoformat()}",
            f"Total: {len(notes)}",
            "",
        ]
        body = [_note_to_markdown(note) for note in notes]
        out_path.write_text("\n".join(header + body), encoding="utf-8")
    elif fmt == "json":
        data = [note.model_dump(mode="json") for note in notes]
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        raise ValueError(f"Unsupported format: {fmt}")

    return out_path
