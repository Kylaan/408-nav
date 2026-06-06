"""留言墙 / 许愿墙的数据层：独立 messages.db，与 nav.db 解耦。"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# 留言类型：key -> 中文标签
MESSAGE_KINDS = {
    "question": "流程/架构疑问",
    "request": "求动画",
    "other": "其他",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL DEFAULT 'other',
    body       TEXT NOT NULL,
    contact    TEXT,
    status     TEXT NOT NULL DEFAULT 'public',   -- public | hidden
    created_at TEXT NOT NULL,                     -- ISO-8601 UTC
    ip         TEXT,
    ua         TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_status_created ON messages(status, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_ip_created     ON messages(ip, created_at);
"""


class WallStore:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def add(self, *, kind: str, body: str, contact: str, ip: str, ua: str) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO messages (kind, body, contact, status, created_at, ip, ua) "
                "VALUES (?, ?, ?, 'public', ?, ?, ?)",
                (kind, body, contact, now, ip, ua),
            )
            return cur.lastrowid

    def list_public(self) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return list(conn.execute(
                "SELECT * FROM messages WHERE status = 'public' ORDER BY created_at DESC"
            ))

    def list_all(self) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return list(conn.execute(
                "SELECT * FROM messages ORDER BY created_at DESC"
            ))

    def set_status(self, mid: int, status: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE messages SET status = ? WHERE id = ?", (status, mid))

    def delete(self, mid: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM messages WHERE id = ?", (mid,))

    def count_recent_by_ip(self, ip: str, since_seconds: int) -> int:
        if not ip:
            return 0
        threshold = (
            datetime.now(timezone.utc) - timedelta(seconds=since_seconds)
        ).isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE ip = ? AND created_at >= ?",
                (ip, threshold),
            ).fetchone()
            return int(row[0]) if row else 0
