"""SQLite storage: users, forced-subscription channels, links, file cache, download log."""
import os
import time

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    username    TEXT,
    full_name   TEXT,
    lang        TEXT,
    first_seen  INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL,
    banned      INTEGER NOT NULL DEFAULT 0,
    blocked_bot INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS channels (
    chat_id  INTEGER PRIMARY KEY,
    title    TEXT NOT NULL,
    link     TEXT NOT NULL,
    active   INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS links (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    url  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS cache (
    key        TEXT PRIMARY KEY,
    file_id    TEXT NOT NULL,
    media_type TEXT NOT NULL,
    title      TEXT,
    created    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS downloads (
    user_id  INTEGER NOT NULL,
    platform TEXT NOT NULL,
    kind     TEXT NOT NULL,
    ts       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_downloads_ts ON downloads(ts);
CREATE INDEX IF NOT EXISTS idx_users_last_seen ON users(last_seen);
"""

_db: aiosqlite.Connection | None = None


async def init(path: str) -> None:
    global _db
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    _db = await aiosqlite.connect(path)
    _db.row_factory = aiosqlite.Row
    await _db.execute("PRAGMA journal_mode=WAL")
    await _db.executescript(SCHEMA)
    await _db.commit()


async def close() -> None:
    if _db:
        await _db.close()


def _conn() -> aiosqlite.Connection:
    assert _db is not None, "db.init() was not called"
    return _db


# ---------- users ----------

async def touch_user(user_id: int, username: str | None, full_name: str) -> aiosqlite.Row:
    now = int(time.time())
    db = _conn()
    await db.execute(
        """INSERT INTO users (id, username, full_name, first_seen, last_seen)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name,
                                         last_seen=excluded.last_seen, blocked_bot=0""",
        (user_id, username, full_name, now, now),
    )
    await db.commit()
    async with db.execute("SELECT * FROM users WHERE id=?", (user_id,)) as cur:
        return await cur.fetchone()


async def set_lang(user_id: int, lang: str) -> None:
    await _conn().execute("UPDATE users SET lang=? WHERE id=?", (lang, user_id))
    await _conn().commit()


async def set_banned(user_id: int, banned: bool) -> bool:
    cur = await _conn().execute("UPDATE users SET banned=? WHERE id=?", (int(banned), user_id))
    await _conn().commit()
    return cur.rowcount > 0


async def mark_blocked(user_id: int) -> None:
    await _conn().execute("UPDATE users SET blocked_bot=1 WHERE id=?", (user_id,))
    await _conn().commit()


async def broadcast_targets() -> list[int]:
    async with _conn().execute("SELECT id FROM users WHERE banned=0 AND blocked_bot=0") as cur:
        return [r[0] for r in await cur.fetchall()]


# ---------- channels ----------

async def add_channel(chat_id: int, title: str, link: str) -> None:
    await _conn().execute(
        """INSERT INTO channels (chat_id, title, link, active) VALUES (?, ?, ?, 1)
           ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, link=excluded.link, active=1""",
        (chat_id, title, link),
    )
    await _conn().commit()


async def remove_channel(chat_id: int) -> None:
    await _conn().execute("DELETE FROM channels WHERE chat_id=?", (chat_id,))
    await _conn().commit()


async def toggle_channel(chat_id: int) -> None:
    await _conn().execute("UPDATE channels SET active = 1 - active WHERE chat_id=?", (chat_id,))
    await _conn().commit()


async def list_channels(active_only: bool = False) -> list[aiosqlite.Row]:
    sql = "SELECT * FROM channels" + (" WHERE active=1" if active_only else "") + " ORDER BY rowid"
    async with _conn().execute(sql) as cur:
        return list(await cur.fetchall())


# ---------- links & cache ----------

async def link_id(url: str) -> int:
    db = _conn()
    await db.execute("INSERT OR IGNORE INTO links (url) VALUES (?)", (url,))
    await db.commit()
    async with db.execute("SELECT id FROM links WHERE url=?", (url,)) as cur:
        return (await cur.fetchone())[0]


async def link_url(link_id_: int) -> str | None:
    async with _conn().execute("SELECT url FROM links WHERE id=?", (link_id_,)) as cur:
        row = await cur.fetchone()
        return row[0] if row else None


async def cache_get(key: str) -> aiosqlite.Row | None:
    async with _conn().execute("SELECT * FROM cache WHERE key=?", (key,)) as cur:
        return await cur.fetchone()


async def cache_put(key: str, file_id: str, media_type: str, title: str | None) -> None:
    await _conn().execute(
        "INSERT OR REPLACE INTO cache (key, file_id, media_type, title, created) VALUES (?, ?, ?, ?, ?)",
        (key, file_id, media_type, title, int(time.time())),
    )
    await _conn().commit()


async def cache_drop(key: str) -> None:
    await _conn().execute("DELETE FROM cache WHERE key=?", (key,))
    await _conn().commit()


# ---------- stats ----------

async def log_download(user_id: int, platform: str, kind: str) -> None:
    await _conn().execute(
        "INSERT INTO downloads (user_id, platform, kind, ts) VALUES (?, ?, ?, ?)",
        (user_id, platform, kind, int(time.time())),
    )
    await _conn().commit()


async def _scalar(sql: str, *args) -> int:
    async with _conn().execute(sql, args) as cur:
        return (await cur.fetchone())[0] or 0


async def stats() -> dict:
    now = int(time.time())
    day, week = now - 86400, now - 7 * 86400
    async with _conn().execute(
        "SELECT platform, COUNT(*) AS n FROM downloads GROUP BY platform ORDER BY n DESC"
    ) as cur:
        by_platform = [(r[0], r[1]) for r in await cur.fetchall()]
    return {
        "users_total": await _scalar("SELECT COUNT(*) FROM users"),
        "users_new_24h": await _scalar("SELECT COUNT(*) FROM users WHERE first_seen>=?", day),
        "users_active_24h": await _scalar("SELECT COUNT(*) FROM users WHERE last_seen>=?", day),
        "users_active_7d": await _scalar("SELECT COUNT(*) FROM users WHERE last_seen>=?", week),
        "users_blocked": await _scalar("SELECT COUNT(*) FROM users WHERE blocked_bot=1"),
        "users_banned": await _scalar("SELECT COUNT(*) FROM users WHERE banned=1"),
        "downloads_total": await _scalar("SELECT COUNT(*) FROM downloads"),
        "downloads_24h": await _scalar("SELECT COUNT(*) FROM downloads WHERE ts>=?", day),
        "by_platform": by_platform,
    }
