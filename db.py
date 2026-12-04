import time
from pathlib import Path
from typing import AsyncIterator

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    first_name  TEXT,
    joined_at   INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL,
    is_banned   INTEGER NOT NULL DEFAULT 0,
    is_blocked  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS required_channels (
    chat_id  INTEGER PRIMARY KEY,
    title    TEXT,
    link     TEXT
);
CREATE TABLE IF NOT EXISTS user_channels (
    owner_id  INTEGER NOT NULL,
    chat_id   INTEGER NOT NULL,
    title     TEXT,
    PRIMARY KEY (owner_id, chat_id)
);
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_last_seen ON users(last_seen);
"""


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA synchronous=NORMAL")
        await self.conn.executescript(SCHEMA)
        await self.conn.commit()

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    # ---------- users ----------

    async def upsert_user(self, user_id: int, username: str | None, first_name: str | None) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO users (user_id, username, first_name, joined_at, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username   = excluded.username,
                first_name = excluded.first_name,
                last_seen  = excluded.last_seen,
                is_blocked = 0
            """,
            (user_id, username, first_name, now, now),
        )
        await self.conn.commit()

    async def is_banned(self, user_id: int) -> bool:
        cur = await self.conn.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        await cur.close()
        return bool(row and row[0])

    async def set_banned(self, user_id: int, banned: bool) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT INTO users (user_id, joined_at, last_seen, is_banned) VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET is_banned = excluded.is_banned
            """,
            (user_id, now, now, int(banned)),
        )
        await self.conn.commit()

    async def mark_blocked(self, user_id: int) -> None:
        await self.conn.execute("UPDATE users SET is_blocked = 1 WHERE user_id = ?", (user_id,))
        await self.conn.commit()

    async def iter_user_ids(self, batch: int = 500) -> AsyncIterator[int]:
        """Keyset pagination, so the table is never loaded into memory at once."""
        last = 0
        while True:
            cur = await self.conn.execute(
                """
                SELECT user_id FROM users
                WHERE user_id > ? AND is_banned = 0 AND is_blocked = 0
                ORDER BY user_id LIMIT ?
                """,
                (last, batch),
            )
            rows = await cur.fetchall()
            await cur.close()
            if not rows:
                return
            for row in rows:
                yield row[0]
            last = rows[-1][0]

    async def stats(self) -> dict[str, int]:
        now = int(time.time())
        queries = {
            "users": ("SELECT COUNT(*) FROM users", ()),
            "active_day": ("SELECT COUNT(*) FROM users WHERE last_seen >= ?", (now - 86400,)),
            "active_week": ("SELECT COUNT(*) FROM users WHERE last_seen >= ?", (now - 7 * 86400,)),
            "blocked": ("SELECT COUNT(*) FROM users WHERE is_blocked = 1", ()),
            "banned": ("SELECT COUNT(*) FROM users WHERE is_banned = 1", ()),
            "required": ("SELECT COUNT(*) FROM required_channels", ()),
            "user_channels": ("SELECT COUNT(*) FROM user_channels", ()),
        }
        out: dict[str, int] = {}
        for key, (sql, params) in queries.items():
            cur = await self.conn.execute(sql, params)
            row = await cur.fetchone()
            await cur.close()
            out[key] = row[0]
        return out

    # ---------- forced join channels ----------

    async def list_required_channels(self) -> list[aiosqlite.Row]:
        cur = await self.conn.execute("SELECT chat_id, title, link FROM required_channels ORDER BY rowid")
        rows = await cur.fetchall()
        await cur.close()
        return rows

    async def add_required_channel(self, chat_id: int, title: str, link: str | None) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO required_channels (chat_id, title, link) VALUES (?, ?, ?)",
            (chat_id, title, link),
        )
        await self.conn.commit()

    async def remove_required_channel(self, chat_id: int) -> None:
        await self.conn.execute("DELETE FROM required_channels WHERE chat_id = ?", (chat_id,))
        await self.conn.commit()

    # ---------- channels owned by users ----------

    async def list_user_channels(self, owner_id: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            "SELECT chat_id, title FROM user_channels WHERE owner_id = ? ORDER BY rowid", (owner_id,)
        )
        rows = await cur.fetchall()
        await cur.close()
        return rows

    async def get_user_channel(self, owner_id: int, chat_id: int) -> aiosqlite.Row | None:
        cur = await self.conn.execute(
            "SELECT chat_id, title FROM user_channels WHERE owner_id = ? AND chat_id = ?",
            (owner_id, chat_id),
        )
        row = await cur.fetchone()
        await cur.close()
        return row

    async def add_user_channel(self, owner_id: int, chat_id: int, title: str) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO user_channels (owner_id, chat_id, title) VALUES (?, ?, ?)",
            (owner_id, chat_id, title),
        )
        await self.conn.commit()

    async def remove_user_channel(self, owner_id: int, chat_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM user_channels WHERE owner_id = ? AND chat_id = ?", (owner_id, chat_id)
        )
        await self.conn.commit()

    # ---------- editable texts ----------

    async def get_setting(self, key: str) -> str | None:
        cur = await self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        await cur.close()
        return row[0] if row else None

    async def set_setting(self, key: str, value: str) -> None:
        await self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.conn.commit()
