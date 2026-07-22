"""CLI 入口：uv run python -m ai_session_miner collect|extract|export ..."""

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
from .extractor import Extractor, LLMClient
from .extractor.llm import LLMError
from .composer import (
    build_candidates,
    compose_candidate,
    list_candidates,
    select_by_note,
    select_by_topic,
    select_interactive,
)
from .exporter import export_notes
from .models import Session
from .storage import Storage


def _desensitize_session(session: Session, terms: ProprietaryTerms) -> Session:
    """对 Session 的 raw、text、events、project、source_path 统一脱敏，并反向校验。"""
    session.project = desensitize_value(session.project, terms)
    session.source_path = desensitize_value(session.source_path, terms)
    for turn in session.turns:
        turn.raw = desensitize_value(turn.raw, terms)
        turn.text = desensitize_value(turn.text, terms)
    # 非对话事件（工具调用序列、压缩事件）同样含敏感信息，必须脱敏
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


def extract_command(
    days: int,
    tool: str,
    dry_run: bool,
    force: bool,
    limit: int | None,
    model: str | None,
    min_score: float | None,
) -> int:
    CONFIG.ensure_dirs()
    storage = Storage(CONFIG.db_path)

    # 读取最新会话快照
    all_sessions = storage.iter_latest_sessions()

    # 按时间和工具过滤
    since = datetime.now(tz=timezone.utc) - timedelta(days=days)
    sessions = [
        s for s in all_sessions
        if s.created_at >= since and (tool == "all" or s.tool == tool)
    ]

    # 构建 LLM 客户端
    llm_client = LLMClient(model=model) if model else None
    extractor = Extractor(
        storage=storage,
        llm_client=llm_client,
        min_score=min_score if min_score is not None else CONFIG.prefilter_min_score,
        progress_callback=print,
    )

    notes, stats = extractor.run(sessions, force=force, dry_run=dry_run, limit=limit)

    print("\n=== summary ===")
    for k, v in stats.summary().items():
        print(f"  {k}: {v}")

    if dry_run:
        print(f"\n  dry-run candidates: {len(notes)}")
        return 0

    print(f"\n  extracted notes: {len(notes)}")
    if stats.failed > 0:
        return 1
    return 0


def export_command(
    out: Path,
    fmt: str,
    min_score: int | None,
    tool: str | None,
) -> int:
    storage = Storage(CONFIG.db_path)
    notes = storage.iter_notes(min_worthiness=min_score)

    if tool:
        notes = [n for n in notes if n.tool == tool]

    export_notes(notes, out, fmt=fmt)  # type: ignore[arg-type]
    print(f"Exported {len(notes)} notes to {out}")
    return 0


def compose_command(
    min_score: int,
    tool: str,
    list_only: bool,
    topic: str | None,
    note_id: str | None,
    with_session: bool,
    out_dir: Path,
) -> int:
    CONFIG.ensure_dirs()
    storage = Storage(CONFIG.db_path)
    terms = ProprietaryTerms.from_file(CONFIG.terms_path)

    notes = storage.iter_notes(min_worthiness=min_score)
    if tool != "all":
        notes = [n for n in notes if n.tool == tool]

    candidates = build_candidates(
        notes, min_score=min_score, exclude_terms=CONFIG.compose_exclude_terms
    )

    if not candidates:
        print("没有符合条件的候选主题。可降低 --min-score，或先 extract 萃取更多会话。")
        return 0

    # 来源日期（取最新快照的 created_at），辅助选题时判断新鲜度
    created_at_map: dict[str, str] = {}
    for c in candidates:
        s = storage.get_latest_session(c.note.tool, c.note.session_id)
        if s and s.created_at:
            created_at_map[c.note.session_id] = s.created_at.isoformat()

    if list_only:
        list_candidates(candidates, created_at_map)
        return 0

    # 选题：--note / --topic 非交互直选，否则交互
    if note_id:
        selected = select_by_note(candidates, note_id)
        if not selected:
            print(f"未找到 session_id={note_id} 的候选，用 --list 查看。")
            return 1
    elif topic:
        selected = select_by_topic(candidates, topic)
        if not selected:
            print(f"未找到主题含 {topic!r} 的候选。")
            return 1
    else:
        list_candidates(candidates, created_at_map)
        selected = select_interactive(candidates)

    if selected is None:
        print("未选择主题，退出。")
        return 0

    print(
        f"\n已选定：{selected.note.topic}"
        f"（{selected.note.tool}/{selected.note.session_id[:8]}，{selected.score}/5）"
    )
    llm = LLMClient()
    try:
        out_path = compose_candidate(
            selected, storage, llm, terms, out_dir, with_session=with_session
        )
    except SensitiveDataLeak as e:
        print(f"[blocked] 成文素材含敏感信息，已拦截：{e.hits[:3]}")
        return 1
    except LLMError as e:
        print(f"[llm-failed] {e}")
        return 1

    print(f"已生成草稿：{out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai_session_miner", description="自动收集 agent 会话并提炼博客素材")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # collect
    collect_parser = subparsers.add_parser("collect", help="采集最近 N 天的会话")
    collect_parser.add_argument("--days", type=int, default=CONFIG.default_days, help="回溯天数（默认 7）")
    collect_parser.add_argument(
        "--tool", choices=["claude", "kimi", "all"], default="all", help="指定工具（默认 all）"
    )
    collect_parser.add_argument("--dry-run", action="store_true", help="只解析+脱敏，不写库")
    collect_parser.add_argument("--terms", default=None, help="专有词词典路径")

    # extract
    extract_parser = subparsers.add_parser("extract", help="萃取已采集会话为结构化笔记")
    extract_parser.add_argument("--days", type=int, default=CONFIG.default_days, help="回溯天数（默认 7）")
    extract_parser.add_argument(
        "--tool", choices=["claude", "kimi", "all"], default="all", help="指定工具（默认 all）"
    )
    extract_parser.add_argument("--dry-run", action="store_true", help="只跑初筛，不调 LLM")
    extract_parser.add_argument("--force", action="store_true", help="忽略缓存强制重萃")
    extract_parser.add_argument("--limit", type=int, default=None, help="最多萃取 N 条候选")
    extract_parser.add_argument("--model", default=None, help="覆盖默认模型")
    extract_parser.add_argument("--min-score", type=float, default=None, help="初筛阈值覆盖")

    # export
    export_parser = subparsers.add_parser("export", help="导出萃取笔记")
    export_parser.add_argument("--out", type=Path, default=Path("notes/extracted_notes.md"), help="输出路径")
    export_parser.add_argument("--format", choices=["md", "json"], default="md", help="输出格式")
    export_parser.add_argument("--min-score", type=int, default=None, help="按 blog_worthiness 过滤")
    export_parser.add_argument("--tool", choices=["claude", "kimi"], default=None, help="按工具过滤")

    # compose
    compose_parser = subparsers.add_parser("compose", help="就单一主题写博客草稿")
    compose_parser.add_argument(
        "--min-score", type=int, default=CONFIG.compose_min_score, help="blog_worthiness 门槛（默认 3）"
    )
    compose_parser.add_argument(
        "--tool", choices=["claude", "kimi", "all"], default="all", help="指定工具（默认 all）"
    )
    compose_parser.add_argument("--list", action="store_true", help="只列候选，不成文")
    compose_parser.add_argument("--topic", default=None, help="按主题关键词非交互直选")
    compose_parser.add_argument("--note", default=None, help="按 session_id 非交互直选")
    compose_parser.add_argument(
        "--with-session", action="store_true", help="成文时附会话正文增强细节"
    )
    compose_parser.add_argument(
        "--out-dir", type=Path, default=CONFIG.drafts_dir, help="草稿输出目录"
    )

    args = parser.parse_args(argv)

    if args.command == "collect":
        return collect_command(args.days, args.tool, args.dry_run, args.terms)
    if args.command == "extract":
        return extract_command(
            args.days,
            args.tool,
            args.dry_run,
            args.force,
            args.limit,
            args.model,
            args.min_score,
        )
    if args.command == "export":
        return export_command(args.out, args.format, args.min_score, args.tool)
    if args.command == "compose":
        return compose_command(
            args.min_score,
            args.tool,
            args.list,
            args.topic,
            args.note,
            args.with_session,
            args.out_dir,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
