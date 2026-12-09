"""Persistent state for watches, page fingerprints and notifications.

The service is otherwise stateless. This is the only thing on disk, and it lives in one
SQLite file inside the mounted data directory, so the container can be replaced freely.
"""
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable, Optional

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "price-retriever.db")))

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product TEXT NOT NULL,
    store TEXT NOT NULL,
    target_price REAL NOT NULL,
    emails TEXT NOT NULL,
    url TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    last_checked_at INTEGER,
    last_price REAL,
    last_status TEXT,
    last_error TEXT,
    last_notified_price REAL,
    last_notified_at INTEGER
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS page_cache (
    url TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    result TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_id INTEGER NOT NULL,
    product TEXT NOT NULL,
    store TEXT NOT NULL,
    price REAL NOT NULL,
    target_price REAL NOT NULL,
    emails TEXT NOT NULL,
    sent_at INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_watches_active ON watches(active);
CREATE INDEX IF NOT EXISTS idx_notifications_watch ON notifications(watch_id, sent_at);
"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init() -> None:
    with _connect() as conn:
        conn.executescript(SCHEMA)


def _row_to_watch(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["emails"] = json.loads(d["emails"])
    d["active"] = bool(d["active"])
    return d


# --- watches ---------------------------------------------------------------

def add_watch(product: str, store: str, target_price: float, emails: Iterable[str],
              url: Optional[str] = None) -> dict:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO watches (product, store, target_price, emails, url, active, created_at)"
            " VALUES (?, ?, ?, ?, ?, 1, ?)",
            (product, store, float(target_price), json.dumps(list(emails)), url, int(time.time())),
        )
        new_id = cur.lastrowid
    return get_watch(new_id)


def get_watch(watch_id: int) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM watches WHERE id = ?", (watch_id,)).fetchone()
        return _row_to_watch(row) if row else None


def list_watches(active_only: bool = False) -> list[dict]:
    q = "SELECT * FROM watches" + (" WHERE active = 1" if active_only else "") + " ORDER BY id"
    with _connect() as conn:
        return [_row_to_watch(r) for r in conn.execute(q).fetchall()]


def update_watch(watch_id: int, **fields) -> Optional[dict]:
    if not fields:
        return get_watch(watch_id)
    if "emails" in fields:
        fields["emails"] = json.dumps(list(fields["emails"]))
    if "active" in fields:
        fields["active"] = 1 if fields["active"] else 0
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _connect() as conn:
        conn.execute(f"UPDATE watches SET {cols} WHERE id = ?", (*fields.values(), watch_id))
    return get_watch(watch_id)


def delete_watch(watch_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
        return cur.rowcount > 0


def due_watches(min_interval: int, limit: int = 5) -> list[dict]:
    """Active watches that are ready for their next check."""
    cutoff = int(time.time()) - min_interval
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM watches WHERE active = 1 AND"
            " (last_checked_at IS NULL OR last_checked_at <= ?)"
            " ORDER BY COALESCE(last_checked_at, 0) ASC LIMIT ?",
            (cutoff, limit),
        ).fetchall()
        return [_row_to_watch(r) for r in rows]


def record_check(watch_id: int, price: Optional[float], status: str, error: str = "") -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE watches SET last_checked_at = ?, last_price = ?, last_status = ?, last_error = ?"
            " WHERE id = ?",
            (int(time.time()), price, status, error[:400], watch_id),
        )


def mark_notified(watch_id: int, price: float) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE watches SET last_notified_price = ?, last_notified_at = ? WHERE id = ?",
            (price, int(time.time()), watch_id),
        )


# --- meta ------------------------------------------------------------------

def meta_get(key: str) -> Optional[str]:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def meta_set(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?)"
                     " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


# --- page cache ------------------------------------------------------------

def cache_get(url: str) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM page_cache WHERE url = ?", (url,)).fetchone()
        if not row:
            return None
        return {"fingerprint": row["fingerprint"], "result": json.loads(row["result"]),
                "updated_at": row["updated_at"]}


def cache_put(url: str, fingerprint: str, result: dict) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO page_cache (url, fingerprint, result, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(url) DO UPDATE SET fingerprint = excluded.fingerprint,"
            " result = excluded.result, updated_at = excluded.updated_at",
            (url, fingerprint, json.dumps(result)[:20000], int(time.time())),
        )


def cache_stats() -> dict:
    with _connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM page_cache").fetchone()["c"]
    return {"cached_pages": n}


# --- notifications ---------------------------------------------------------

def record_notification(watch_id: int, product: str, store: str, price: float,
                        target_price: float, emails: Iterable[str], ok: bool,
                        detail: str = "") -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO notifications (watch_id, product, store, price, target_price, emails,"
            " sent_at, ok, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (watch_id, product, store, float(price), float(target_price),
             json.dumps(list(emails)), int(time.time()), 1 if ok else 0, detail[:400]),
        )


def list_notifications(limit: int = 50) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["emails"] = json.loads(d["emails"])
        out.append(d)
    return out
