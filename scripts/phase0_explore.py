#!/usr/bin/env python3
"""Phase 0：探查本机 Claude / Kimi 会话文件格式。

- 列出最近一周的会话文件
- 统计 .jsonl 中各 type 的分布与字段结构
- 输出脱敏后的示例到 samples/
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 可配置路径
# ---------------------------------------------------------------------------
CLAUDE_HOME = Path(os.environ.get("CLAUDE_HOME", Path.home() / ".claude"))
KIMI_HOME = Path(os.environ.get("KIMI_CODE_HOME", Path.home() / ".kimi-code"))
SAMPLES_DIR = Path("samples")
DAYS_BACK = 7

# ---------------------------------------------------------------------------
# 脱敏规则（Phase 0 也要对示例脱敏）
# ---------------------------------------------------------------------------
# 注意：这些规则只用于 Phase 0 的样本输出。Phase 1 会抽象为可配置的 anonymizer 模块。
_SENSITIVE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # 1. API key（OpenAI / Anthropic 风格）
    (re.compile(r"\b(sk-[a-zA-Z0-9_-]{20,})\b", re.IGNORECASE), "<API_KEY>"),
    # 2. 邮箱地址
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<EMAIL>"),
    # 3. IPv4 地址
    (re.compile(r"\b(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)){3}\b"), "<IP>"),
    # 4. 内网 / 公司域名
    (
        re.compile(
            r"\b(?:[a-zA-Z0-9_-]+\.)*(?:taosdata\.com|tdengine\.com|"
            r"internal|corp|local|lan|private|svc|cluster|k8s)\b",
            re.IGNORECASE,
        ),
        "<INTERNAL_DOMAIN>",
    ),
    # 5. 密码 / secret 赋值
    (re.compile(r"(password|passwd|pwd|secret)\s*[:=]\s*[^\s\"']+", re.IGNORECASE), r"\1=<SECRET>"),
]

_REDACTED_VALUE_KEYS = frozenset({
    "api_key", "token", "secret", "password", "passwd", "pwd",
    "access_token", "refresh_token", "signature", "authorization",
})


def desensitize_text(text: str) -> str:
    """对纯文本进行脱敏。"""
    for pattern, replacement in _SENSITIVE_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def is_image_block(value: Any) -> bool:
    """判断是否为 base64 图片块，是则整体替换为占位。"""
    if not isinstance(value, dict):
        return False
    if value.get("type") != "image":
        return False
    source = value.get("source")
    if isinstance(source, dict) and source.get("type") == "base64":
        return True
    # Kimi 等可能直接把 data URL 放在 url/data 里
    if isinstance(source, dict) and ("data" in source or "url" in source):
        data = source.get("data", "")
        url = source.get("url", "")
        if isinstance(data, str) and data.startswith("data:image"):
            return True
        if isinstance(url, str) and url.startswith("data:image"):
            return True
    return False


def desensitize_value(value: Any) -> Any:
    """递归脱敏 JSON 可序列化对象。"""
    if is_image_block(value):
        return {"type": "image", "source": "<IMAGE>"}
    if isinstance(value, str):
        return desensitize_text(value)
    if isinstance(value, dict):
        return {
            k: "<REDACTED>" if k.lower() in _REDACTED_VALUE_KEYS else desensitize_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [desensitize_value(v) for v in value]
    return value


def truncate_value(value: Any, max_len: int = 2000) -> Any:
    """截断超长字符串，便于示例阅读。"""
    if isinstance(value, str) and len(value) > max_len:
        return value[:max_len] + "…"
    if isinstance(value, dict):
        return {k: truncate_value(v, max_len) for k, v in value.items()}
    if isinstance(value, list):
        return [truncate_value(v, max_len) for v in value]
    return value


def iter_jsonl(path: Path) -> list[dict[str, Any]]:
    """安全读取 jsonl，跳过非法行。"""
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"  [warn] {path}:{i} JSON decode error: {e}", file=sys.stderr)
    return records


def collect_claude_sessions(since: datetime) -> list[Path]:
    """收集最近修改的 Claude 主会话 jsonl。"""
    projects_dir = CLAUDE_HOME / "projects"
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


def collect_kimi_sessions(since: datetime) -> list[Path]:
    """收集最近修改的 Kimi 主会话 wire.jsonl。"""
    sessions_dir = KIMI_HOME / "sessions"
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


def summarize_fields(records: list[dict[str, Any]]) -> dict[str, set[str]]:
    """按 type 汇总出现过的字段名。"""
    fields_by_type: dict[str, set[str]] = defaultdict(set)
    for rec in records:
        rec_type = rec.get("type", "<no-type>")
        fields_by_type[str(rec_type)].update(rec.keys())
    return {k: v for k, v in sorted(fields_by_type.items())}


def write_sample(tool: str, session_id: str, records: list[dict[str, Any]]) -> Path:
    """写入脱敏并截断后的示例。"""
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", session_id)
    out = SAMPLES_DIR / f"{tool}_{safe_id}.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(truncate_value(desensitize_value(rec)), ensure_ascii=False) + "\n")
    return out


def explore_claude() -> None:
    print("=" * 72)
    print("Claude Code CLI")
    print("=" * 72)

    since = datetime.now(tz=timezone.utc) - timedelta(days=DAYS_BACK)
    files = collect_claude_sessions(since)
    print(f"最近 {DAYS_BACK} 天主会话文件数: {len(files)}")

    for path in files:
        records = iter_jsonl(path)
        if not records:
            continue

        type_counts = Counter(str(r.get("type", "<no-type>")) for r in records)
        fields_by_type = summarize_fields(records)

        project = path.parent.name
        session_id = path.stem
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()

        print(f"\n文件: {path}")
        print(f"  项目: {project}")
        print(f"  会话: {session_id}")
        print(f"  修改时间: {mtime}")
        print(f"  记录数: {len(records)}")
        print(f"  type 分布: {dict(type_counts)}")
        print("  字段结构（按 type）:")
        for t, fields in fields_by_type.items():
            print(f"    {t}: {sorted(fields)}")

        # 选取有代表性的记录：前 3 条（通常是元数据）+ 前 12 条 user/assistant/attachment/tool
        selected = records[:3]
        for rec in records[3:]:
            if rec.get("type") in ("user", "assistant", "attachment"):
                selected.append(rec)
            if len(selected) >= 15:
                break
        sample_path = write_sample("claude", session_id, selected)
        print(f"  脱敏示例: {sample_path}")


def explore_kimi() -> None:
    print("\n" + "=" * 72)
    print("Kimi Code CLI")
    print("=" * 72)

    since = datetime.now(tz=timezone.utc) - timedelta(days=DAYS_BACK)
    files = collect_kimi_sessions(since)
    print(f"最近 {DAYS_BACK} 天主会话文件数: {len(files)}")

    index_file = KIMI_HOME / "session_index.jsonl"
    if index_file.exists():
        print(f"发现会话索引: {index_file}")
        idx = iter_jsonl(index_file)
        recent = []
        for r in idx:
            sd = r.get("sessionDir")
            if sd and Path(sd).exists():
                if datetime.fromtimestamp(Path(sd).stat().st_mtime, tz=timezone.utc) >= since:
                    recent.append(r)
        print(f"  索引中最近 {DAYS_BACK} 天会话数: {len(recent)}")

    for path in files:
        records = iter_jsonl(path)
        if not records:
            continue

        type_counts = Counter(str(r.get("type", "<no-type>")) for r in records)
        fields_by_type = summarize_fields(records)

        session_id = path.parents[2].name  # session_<uuid>
        workdir_key = path.parents[3].name
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()

        print(f"\n文件: {path}")
        print(f"  workDirKey: {workdir_key}")
        print(f"  会话: {session_id}")
        print(f"  修改时间: {mtime}")
        print(f"  记录数: {len(records)}")
        print(f"  type 分布: {dict(type_counts)}")
        print("  字段结构（按 type）:")
        for t, fields in fields_by_type.items():
            print(f"    {t}: {sorted(fields)}")

        # 选取有代表性的记录：前 3 条（metadata/config）+ 前 12 条业务记录
        selected = records[:3]
        for rec in records[3:]:
            if rec.get("type") in (
                "turn.prompt", "context.append_message", "context.append_loop_event",
                "permission.record_approval_result", "context.apply_compaction",
            ):
                selected.append(rec)
            if len(selected) >= 15:
                break
        sample_path = write_sample("kimi", session_id, selected)
        print(f"  脱敏示例: {sample_path}")


def main() -> int:
    print(f"Phase 0 格式探查 - {datetime.now(tz=timezone.utc).isoformat()}")
    explore_claude()
    explore_kimi()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
