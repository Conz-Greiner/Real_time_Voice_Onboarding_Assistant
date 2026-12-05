"""SQLite database bootstrap (WAL mode, schema creation)."""
from __future__ import annotations

import logging
from pathlib import Path

import aiosqlite

log = logging.getLogger("db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id               INTEGER PRIMARY KEY,
    full_name        TEXT NOT NULL UNIQUE,
    email            TEXT NOT NULL,
    phone            TEXT NOT NULL,
    balance          REAL NOT NULL,
    last_order       TEXT,
    last_order_date  TEXT,
    member_since     TEXT
);

CREATE TABLE IF NOT EXISTS calls (
    id              TEXT PRIMARY KEY,
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    duration_s      REAL,
    user_id         INTEGER,
    user_name       TEXT,
    verified        INTEGER NOT NULL DEFAULT 0,
    outcome         TEXT,
    turn_count      INTEGER,
    avg_response_ms REAL,
    transcript      TEXT,
    tool_calls      TEXT
);

CREATE INDEX IF NOT EXISTS idx_calls_started ON calls(started_at DESC);
"""

SEED_USERS = [
    {
        "full_name": "John Doe",
        "email": "john.doe@example.com",
        "phone": "+1-415-555-0107",
        "balance": 5400.00,
        "last_order": "MacBook Pro 14-inch M4 Pro",
        "last_order_date": "2026-11-18",
        "member_since": "2024-03-12",
    },
    {
        "full_name": "Sarah Chen",
        "email": "sarah.chen@example.com",
        "phone": "+1-646-555-0139",
        "balance": 12850.50,
        "last_order": "Sony WH-1000XM6 Wireless Headphones",
        "last_order_date": "2026-10-02",
        "member_since": "2023-08-30",
    },
    {
        "full_name": "Marcus Webb",
        "email": "marcus.webb@example.com",
        "phone": "+1-312-555-0173",
        "balance": 320.75,
        "last_order": "Anker 737 Power Bank",
        "last_order_date": "2026-08-21",
        "member_since": "2025-01-15",
    },
]


async def connect(db_path: Path) -> aiosqlite.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(db_path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA foreign_keys=ON")
    await db.executescript(SCHEMA)
    await db.commit()
    log.info("SQLite ready at %s", db_path)
    return db


async def seed(db: aiosqlite.Connection) -> None:
    """Insert the three demo profiles (idempotent)."""
    for i, u in enumerate(SEED_USERS, start=1):
        await db.execute(
            """
            INSERT OR IGNORE INTO users
            (id, full_name, email, phone, balance, last_order, last_order_date, member_since)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                i,
                u["full_name"],
                u["email"],
                u["phone"],
                u["balance"],
                u["last_order"],
                u["last_order_date"],
                u["member_since"],
            ),
        )
    await db.commit()
