"""Data access helpers (users + call summaries)."""
from __future__ import annotations

import json
from typing import Any

import aiosqlite


async def fetch_users(db: aiosqlite.Connection) -> list[aiosqlite.Row]:
    async with db.execute("SELECT * FROM users ORDER BY id") as cur:
        return await cur.fetchall()


async def fetch_user(db: aiosqlite.Connection, user_id: int) -> aiosqlite.Row | None:
    async with db.execute("SELECT * FROM users WHERE id = ?", (user_id,)) as cur:
        return await cur.fetchone()


async def save_call(
    db: aiosqlite.Connection,
    *,
    call_id: str,
    started_at: str,
    ended_at: str,
    duration_s: float,
    user_name: str | None,
    verified: bool,
    outcome: str,
    turn_count: int,
    avg_response_ms: float | None,
    transcript: list[dict],
    tool_calls: list[dict],
) -> None:
    await db.execute(
        """
        INSERT INTO calls (id, started_at, ended_at, duration_s, user_id, user_name,
                           verified, outcome, turn_count, avg_response_ms,
                           transcript, tool_calls)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            ended_at=excluded.ended_at,
            duration_s=excluded.duration_s,
            user_name=excluded.user_name,
            verified=excluded.verified,
            outcome=excluded.outcome,
            turn_count=excluded.turn_count,
            avg_response_ms=excluded.avg_response_ms,
            transcript=excluded.transcript,
            tool_calls=excluded.tool_calls
        """,
        (
            call_id,
            started_at,
            ended_at,
            duration_s,
            None,
            user_name,
            1 if verified else 0,
            outcome,
            turn_count,
            avg_response_ms,
            json.dumps(transcript, ensure_ascii=False),
            json.dumps(tool_calls, ensure_ascii=False),
        ),
    )
    await db.commit()


def _row_to_call(row: aiosqlite.Row, detail: bool) -> dict[str, Any]:
    call = {
        "callId": row["id"],
        "startedAt": row["started_at"],
        "endedAt": row["ended_at"],
        "durationS": row["duration_s"],
        "userName": row["user_name"],
        "verified": bool(row["verified"]),
        "outcome": row["outcome"],
        "turns": row["turn_count"],
        "avgResponseMs": round(row["avg_response_ms"]) if row["avg_response_ms"] else None,
    }
    if detail:
        call["transcript"] = json.loads(row["transcript"] or "[]")
        call["toolCalls"] = json.loads(row["tool_calls"] or "[]")
    return call


async def list_calls(db: aiosqlite.Connection, limit: int = 50) -> list[dict]:
    async with db.execute(
        "SELECT * FROM calls ORDER BY started_at DESC LIMIT ?", (limit,)
    ) as cur:
        return [_row_to_call(r, detail=False) for r in await cur.fetchall()]


async def get_call(db: aiosqlite.Connection, call_id: str) -> dict | None:
    async with db.execute("SELECT * FROM calls WHERE id = ?", (call_id,)) as cur:
        row = await cur.fetchone()
    return _row_to_call(row, detail=True) if row else None
