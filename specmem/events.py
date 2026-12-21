"""Opt-in append-only session-event FTS5 log ("Bitter Lesson" raw trajectory search).

Stores verbatim session tool/error/outcome snippets scoped by (repo_id, agent) with
explicit TTL and Forget support. Never auto-injected into prompts; searched on demand.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path


def _fts_query(query: str) -> str:
    terms = list(dict.fromkeys(re.findall(r"[A-Za-z0-9_]+", query[:1000])))[:10]
    return " OR ".join(f'"{t}"' for t in terms)


class SessionEventLog:
    """Local SQLite FTS5 store for verbatim coding-session trajectories."""

    def __init__(self, db_path: str | Path, *, repo_id: str, agent: str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.repo_id = repo_id
        self.agent = agent
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repo_id TEXT NOT NULL,
                agent TEXT NOT NULL,
                session_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL
            )
            """
        )
        self._conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS session_events_fts
            USING fts5(text, content='session_events', content_rowid='id')
            """
        )
        user_version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if user_version < 2:
            self._conn.execute(
                "INSERT INTO session_events_fts(session_events_fts) VALUES('rebuild')"
            )
            self._conn.execute("PRAGMA user_version = 2")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def append(
        self,
        text: str,
        *,
        session_id: str = "",
        kind: str = "trajectory",
        ttl_seconds: int | None = 14 * 86400,
    ) -> int:
        cleaned = str(text or "").strip()[:8000]
        if not cleaned:
            raise ValueError("Event text cannot be empty")
        now = time.time()
        exp = (now + max(60, int(ttl_seconds))) if ttl_seconds is not None else None
        cur = self._conn.execute(
            """
            INSERT INTO session_events(repo_id, agent, session_id, kind, text, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (self.repo_id, self.agent, session_id, kind, cleaned, now, exp),
        )
        rowid = int(cur.lastrowid)
        self._conn.execute(
            "INSERT INTO session_events_fts(rowid, text) VALUES (?, ?)", (rowid, cleaned)
        )
        self._conn.commit()
        return rowid

    def search(self, query: str, *, limit: int = 5) -> dict:
        fts = _fts_query(query)
        if not fts:
            return {"untrusted_data": True, "items": []}
        now = time.time()
        rows = self._conn.execute(
            """
            SELECT e.id, e.session_id, e.kind, e.text, e.created_at
            FROM session_events_fts f
            JOIN session_events e ON e.id = f.rowid
            WHERE session_events_fts MATCH ?
              AND e.repo_id = ?
              AND e.agent = ?
              AND (e.expires_at IS NULL OR e.expires_at > ?)
            ORDER BY bm25(session_events_fts)
            LIMIT ?
            """,
            (fts, self.repo_id, self.agent, now, max(1, min(int(limit), 20))),
        ).fetchall()
        return {
            "untrusted_data": True,
            "items": [
                {
                    "id": r[0],
                    "session_id": r[1],
                    "kind": r[2],
                    "text": r[3],
                    "created_at": r[4],
                }
                for r in rows
            ],
        }

    def forget_session(self, session_id: str) -> int:
        rows = self._conn.execute(
            "SELECT id, text FROM session_events WHERE repo_id = ? AND agent = ? AND session_id = ?",
            (self.repo_id, self.agent, session_id),
        ).fetchall()
        if not rows:
            return 0
        self._conn.executemany(
            "INSERT INTO session_events_fts(session_events_fts, rowid, text) VALUES ('delete', ?, ?)",
            rows,
        )
        self._conn.execute(
            "DELETE FROM session_events WHERE repo_id = ? AND agent = ? AND session_id = ?",
            (self.repo_id, self.agent, session_id),
        )
        self._conn.commit()
        return len(rows)

    def prune_expired(self) -> int:
        now = time.time()
        rows = self._conn.execute(
            "SELECT id, text FROM session_events WHERE repo_id = ? AND agent = ? "
            "AND expires_at IS NOT NULL AND expires_at <= ?",
            (self.repo_id, self.agent, now),
        ).fetchall()
        if not rows:
            return 0
        self._conn.executemany(
            "INSERT INTO session_events_fts(session_events_fts, rowid, text) VALUES ('delete', ?, ?)",
            rows,
        )
        self._conn.execute(
            "DELETE FROM session_events WHERE repo_id = ? AND agent = ? "
            "AND expires_at IS NOT NULL AND expires_at <= ?",
            (self.repo_id, self.agent, now),
        )
        self._conn.commit()
        return len(rows)
