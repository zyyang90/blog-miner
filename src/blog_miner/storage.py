"""SQLite 存储：已处理会话 + 会话快照。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import Session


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
                """
            )
            conn.commit()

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
