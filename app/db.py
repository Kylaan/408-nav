import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS animations (
    key           TEXT PRIMARY KEY,           -- S3 object key
    etag          TEXT NOT NULL,
    size          INTEGER NOT NULL,
    last_modified TEXT NOT NULL,              -- ISO-8601 UTC
    local_path    TEXT NOT NULL,              -- relative to DATA_DIR
    folder        TEXT NOT NULL DEFAULT '',   -- parent folder hint from key
    content_hash  TEXT,                       -- md5 of file content, for dedup
    is_duplicate  INTEGER NOT NULL DEFAULT 0, -- 1 = 与某 canonical 内容相同，前端隐藏
    title         TEXT,                       -- AI title
    category      TEXT,                       -- AI category
    summary       TEXT,                       -- AI summary
    tags          TEXT,                       -- JSON array of strings
    analyzed_at   TEXT,                       -- ISO-8601 UTC
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_animations_category ON animations(category);
CREATE INDEX IF NOT EXISTS idx_animations_folder   ON animations(folder);
"""


class Database:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    def _migrate(self, conn):
        """给已存在的旧库补列（CREATE TABLE IF NOT EXISTS 不会改已有表结构）。"""
        cols = {r[1] for r in conn.execute("PRAGMA table_info(animations)")}
        if "content_hash" not in cols:
            conn.execute("ALTER TABLE animations ADD COLUMN content_hash TEXT")
        if "is_duplicate" not in cols:
            conn.execute(
                "ALTER TABLE animations ADD COLUMN is_duplicate INTEGER NOT NULL DEFAULT 0"
            )

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def get(self, key: str) -> Optional[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute("SELECT * FROM animations WHERE key = ?", (key,)).fetchone()

    def upsert(self, **fields):
        cols = ", ".join(fields.keys())
        placeholders = ", ".join(f":{k}" for k in fields)
        update = ", ".join(f"{k}=excluded.{k}" for k in fields if k != "key")
        sql = (
            f"INSERT INTO animations ({cols}) VALUES ({placeholders}) "
            f"ON CONFLICT(key) DO UPDATE SET {update}"
        )
        with self._conn() as conn:
            conn.execute(sql, fields)

    def delete(self, key: str):
        with self._conn() as conn:
            conn.execute("DELETE FROM animations WHERE key = ?", (key,))

    def all_keys(self) -> set[str]:
        with self._conn() as conn:
            return {r[0] for r in conn.execute("SELECT key FROM animations")}

    def list_all(self) -> list[sqlite3.Row]:
        """只返回 canonical（is_duplicate=0）的条目，重复内容对前端隐藏。"""
        with self._conn() as conn:
            return list(conn.execute(
                "SELECT * FROM animations WHERE is_duplicate = 0 "
                "ORDER BY category IS NULL, category, folder, title, key"
            ))
