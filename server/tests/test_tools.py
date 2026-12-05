"""Tool layer: policy gating + fuzzy name matching against the seeded CRM."""
from __future__ import annotations

import asyncio

import pytest

from agent.tools import CallFlow, execute_tool
from db.database import connect, seed


@pytest.fixture()
def db(tmp_path):
    async def make():
        conn = await connect(tmp_path / "test.db")
        await seed(conn)
        return conn

    conn = asyncio.run(make())
    yield conn
    asyncio.run(conn.close())


def run(coro):
    return asyncio.run(coro)


def test_lookup_user_exact(db):
    flow = CallFlow()
    result, ok = run(execute_tool(db, flow, "lookup_user", {"full_name": "John Doe"}))
    assert ok and result["found"] and result["verified"]
    assert result["account"]["full_name"] == "John Doe"
    assert result["account"]["balance_usd"] == "$5,400.00"
    assert result["account"]["last_order"] == "MacBook Pro 14-inch M4 Pro"
    assert flow.stage == "verified"
    assert flow.verified_user == {"id": 1, "full_name": "John Doe"}


def test_lookup_user_first_name(db):
    result, ok = run(execute_tool(db, CallFlow(), "lookup_user", {"full_name": "Sarah"}))
    assert ok and result["found"]
    assert result["account"]["full_name"] == "Sarah Chen"


def test_lookup_user_transcription_typo(db):
    # Whisper mis-hearing "John" as "Jhon" must still match (ratio ~0.875).
    result, ok = run(execute_tool(db, CallFlow(), "lookup_user", {"full_name": "Jhon Doe"}))
    assert ok and result["found"]
    assert result["account"]["full_name"] == "John Doe"


def test_lookup_user_unknown_name(db):
    flow = CallFlow()
    result, ok = run(execute_tool(db, flow, "lookup_user", {"full_name": "Alice Smith"}))
    assert not ok and result["found"] is False
    assert "message" in result
    assert flow.verified_user is None  # policy: nothing got verified


def test_lookup_user_missing_argument(db):
    result, ok = run(execute_tool(db, CallFlow(), "lookup_user", {}))
    assert not ok and result["error"]


def test_account_info_blocked_before_verification(db):
    """The policy gate: no account data without a successful lookup, ever."""
    flow = CallFlow()
    result, ok = run(execute_tool(db, flow, "get_account_info", {}))
    assert not ok
    assert result["error"] == "NOT_VERIFIED"
    assert flow.stage == "greeting"


def test_account_info_after_verification(db):
    flow = CallFlow()
    run(execute_tool(db, flow, "lookup_user", {"full_name": "Marcus Webb"}))
    result, ok = run(execute_tool(db, flow, "get_account_info", {}))
    assert ok
    assert result["account"]["balance_usd"] == "$320.75"
    assert flow.stage == "service"


def test_escalation_flow(db):
    flow = CallFlow()
    result, ok = run(
        execute_tool(db, flow, "escalate_to_human", {"reason": "customer frustrated"})
    )
    assert ok and result["status"] == "escalation_requested"
    assert flow.stage == "escalated" and flow.outcome_hint == "escalated"


def test_end_call_flow(db):
    flow = CallFlow()
    result, ok = run(
        execute_tool(db, flow, "end_call", {"summary": "answered balance question"})
    )
    assert ok and result["status"] == "ended"
    assert flow.stage == "ended" and flow.outcome_hint == "completed"


def test_unknown_tool(db):
    result, ok = run(execute_tool(db, CallFlow(), "delete_database", {}))
    assert not ok and "Unknown tool" in result["error"]
