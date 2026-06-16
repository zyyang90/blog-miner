"""CLI 入口：uv run python -m blog_miner collect ..."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .anonymizer import (
    ProprietaryTerms,
    SensitiveDataLeak,
    assert_clean,
    desensitize_value,
)
from .collectors import ClaudeCollector, KimiCollector
from .config import CONFIG
from .models import Session
from .storage import Storage


def _desensitize_session(session: Session, terms: ProprietaryTerms) -> Session:
    """对 Session 的 raw、text、project、source_path、events 统一脱敏，并反向校验。"""
    session.project = desensitize_value(session.project, terms)
    session.source_path = desensitize_value(session.source_path, terms)
    for turn in session.turns:
        turn.raw = desensitize_value(turn.raw, terms)
        turn.text = desensitize_value(turn.text, terms)
    # 工具调用序列（含路径 / 参数 / 专有词）同样要脱敏
    session.events = [desensitize_value(ev, terms) for ev in session.events]
    assert_clean(session.model_dump(), terms)
    return session


def collect_command(days: int, tool: str, dry_run: bool, terms_path: str | None = None) -> int:
    CONFIG.ensure_dirs()
    terms_path_obj = Path(terms_path) if terms_path else CONFIG.terms_path
    terms = ProprietaryTerms.from_file(terms_path_obj)

    since = datetime.now(tz=timezone.utc) - timedelta(days=days)

    collectors: list[ClaudeCollector | KimiCollector] = []
    if tool in ("all", "claude"):
        collectors.append(ClaudeCollector())
    if tool in ("all", "kimi"):
        collectors.append(KimiCollector())

    if dry_run:
        storage: Storage | None = None
    else:
        storage = Storage(CONFIG.db_path)

    total_stats = {"discovered": 0, "inserted": 0, "updated": 0, "skipped": 0, "failed": 0}

    for collector in collectors:
        print(f"\n[{collector.tool}] scanning since {since.isoformat()} ...")
        sessions = collector.collect(since)
        print(f"  discovered: {len(sessions)}")
        total_stats["discovered"] += len(sessions)

        for session in sessions:
            try:
                _desensitize_session(session, terms)
            except SensitiveDataLeak as e:
                print(f"  [leak] {session.session_id}: {e}")
                print(f"    hits: {e.hits[:3]}")
                total_stats["failed"] += 1
                continue

            if dry_run:
                print(f"  [dry-run] {session.session_id}: {len(session.turns)} turns")
                continue

            if storage is None:
                continue

            result = storage.save(session)
            action = result["action"]
            total_stats[action] += 1
            print(f"  [{action}] {session.session_id}: {result['turns']} turns")

    print("\n=== summary ===")
    for k, v in total_stats.items():
        print(f"  {k}: {v}")

    if total_stats["failed"] > 0:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blog_miner", description="自动收集 agent 会话并固化快照")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect_parser = subparsers.add_parser("collect", help="采集最近 N 天的会话")
    collect_parser.add_argument("--days", type=int, default=CONFIG.default_days, help="回溯天数（默认 7）")
    collect_parser.add_argument(
        "--tool", choices=["claude", "kimi", "all"], default="all", help="指定工具（默认 all）"
    )
    collect_parser.add_argument("--dry-run", action="store_true", help="只解析+脱敏，不写库")
    collect_parser.add_argument("--terms", default=None, help="专有词词典路径")

    args = parser.parse_args(argv)

    if args.command == "collect":
        return collect_command(args.days, args.tool, args.dry_run, args.terms)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
