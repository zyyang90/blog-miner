"""SQLite 存储：已处理会话 + 会话快照。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import ExtractedNote, Session


class Storage:
    """SQLite 存储层。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed_sessions (
                    tool TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    source_path TEXT,
                    content_hash TEXT,
                    first_seen TEXT,
                    last_seen TEXT,
                    turn_count INTEGER,
                    PRIMARY KEY (tool, session_id)
                );

                CREATE TABLE IF NOT EXISTS session_snapshots (
                    tool TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    snapshot_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (tool, session_id, snapshot_at)
                );

                CREATE TABLE IF NOT EXISTS extracted_notes (
                    tool TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    note_json TEXT NOT NULL,
                    model TEXT,
                    extracted_at TEXT,
                    PRIMARY KEY (tool, session_id, content_hash)
                );
                """
            )
            conn.commit()

    def iter_latest_sessions(self) -> list[Session]:
        """每个 (tool, session_id) 取最新快照，反序列化为 Session。"""
        sessions: list[Session] = []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT s1.payload_json
                FROM session_snapshots s1
                INNER JOIN (
                    SELECT tool, session_id, MAX(snapshot_at) AS max_at
                    FROM session_snapshots
                    GROUP BY tool, session_id
                ) s2 ON s1.tool = s2.tool AND s1.session_id = s2.session_id AND s1.snapshot_at = s2.max_at
                ORDER BY s1.snapshot_at DESC
                """
            ).fetchall()
            for row in rows:
                sessions.append(Session.model_validate_json(row["payload_json"]))
        return sessions

    def get_cached_note(self, tool: str, session_id: str, content_hash: str) -> ExtractedNote | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT note_json FROM extracted_notes WHERE tool = ? AND session_id = ? AND content_hash = ?",
                (tool, session_id, content_hash),
            ).fetchone()
            if row:
                return ExtractedNote.model_validate_json(row["note_json"])
            return None

    def save_note(self, note: ExtractedNote) -> None:
        with self._connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO extracted_notes (tool, session_id, content_hash, note_json, model, extracted_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    note.tool,
                    note.session_id,
                    note.content_hash,
                    note.model_dump_json(),
                    note.model,
                    note.extracted_at.isoformat(),
                ),
            )
            conn.commit()

    def iter_notes(self, min_worthiness: int | None = None) -> list[ExtractedNote]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT note_json FROM extracted_notes ORDER BY extracted_at DESC"
            ).fetchall()

        notes = [ExtractedNote.model_validate_json(row["note_json"]) for row in rows]
        if min_worthiness is not None:
            notes = [n for n in notes if n.blog_worthiness >= min_worthiness]
        return notes

    def save(self, session: Session) -> dict[str, Any]:
        """保存会话。返回 {'action': 'inserted'|'updated'|'skipped', ...}。"""
        now = datetime.now(tz=timezone.utc).isoformat()
        content_hash = session.content_hash()

        with self._connection() as conn:
            row = conn.execute(
                "SELECT content_hash FROM processed_sessions WHERE tool = ? AND session_id = ?",
                (session.tool, session.session_id),
            ).fetchone()

            if row is None:
                action = "inserted"
                conn.execute(
                    """
                    INSERT INTO processed_sessions (tool, session_id, source_path, content_hash, first_seen, last_seen, turn_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session.tool,
                        session.session_id,
                        session.source_path,
                        content_hash,
                        now,
                        now,
                        len(session.turns),
                    ),
                )
            else:
                existing_hash = row["content_hash"]
                if existing_hash == content_hash:
                    # 仅更新 last_seen
                    conn.execute(
                        "UPDATE processed_sessions SET last_seen = ? WHERE tool = ? AND session_id = ?",
                        (now, session.tool, session.session_id),
                    )
                    action = "skipped"
                else:
                    action = "updated"
                    conn.execute(
                        """
                        UPDATE processed_sessions
                        SET source_path = ?, content_hash = ?, last_seen = ?, turn_count = ?
                        WHERE tool = ? AND session_id = ?
                        """,
                        (
                            session.source_path,
                            content_hash,
                            now,
                            len(session.turns),
                            session.tool,
                            session.session_id,
                        ),
                    )

            #  Always write a new snapshot for inserted/updated; for skipped, still snapshot to capture latest state
            #  Actually per plan: "变了 → 追加一条新 snapshot". For skipped we can skip snapshot to save space.
            if action in ("inserted", "updated"):
                conn.execute(
                    """
                    INSERT INTO session_snapshots (tool, session_id, snapshot_at, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (session.tool, session.session_id, now, session.model_dump_json()),
                )

            conn.commit()

        return {
            "tool": session.tool,
            "session_id": session.session_id,
            "action": action,
            "turns": len(session.turns),
        }

    def list_sessions(self, tool: str | None = None) -> list[dict[str, Any]]:
        with self._connection() as conn:
            if tool:
                rows = conn.execute(
                    "SELECT * FROM processed_sessions WHERE tool = ? ORDER BY last_seen DESC",
                    (tool,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM processed_sessions ORDER BY last_seen DESC").fetchall()
            return [dict(row) for row in rows]

    def get_snapshots(self, tool: str, session_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM session_snapshots
                WHERE tool = ? AND session_id = ?
                ORDER BY snapshot_at DESC
                """,
                (tool, session_id),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_latest_session(self, tool: str, session_id: str) -> Session | None:
        """取指定 (tool, session_id) 的最新快照，反序列化为 Session。

        供博客成文的 --with-session（附会话 turn.text）与候选来源日期使用。
        """
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT payload_json FROM session_snapshots
                WHERE tool = ? AND session_id = ?
                ORDER BY snapshot_at DESC LIMIT 1
                """,
                (tool, session_id),
            ).fetchone()
        if row is None:
            return None
        return Session.model_validate_json(row["payload_json"])
