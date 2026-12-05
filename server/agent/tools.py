"""Agent tools + flow state + policy gating.

Production pattern: the LLM *decides* which tool to call, but the server
*enforces* policy. Account data is only ever returned after a successful
``lookup_user``, no matter what the model tries. The flow state lives in
``CallFlow`` (plain data, easy to persist) instead of inside the prompt.
"""
from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import db.repo as repo

log = logging.getLogger("tools")

# --------------------------------------------------------------------- schemas

TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "lookup_user",
            "description": (
                "Look up a customer account by full name (first name works too). "
                "Call this as soon as the customer says their name; on success the "
                "account is verified."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "full_name": {
                        "type": "string",
                        "description": "The customer's full name, e.g. 'John Doe'.",
                    }
                },
                "required": ["full_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_account_info",
            "description": (
                "Get the verified customer's account overview: balance, last "
                "order, contact info. Only works after lookup_user succeeded."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_human",
            "description": (
                "Transfer the call to a human agent - use when the customer "
                "asks for a person, is frustrated, or the request is not "
                "something you can handle."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Short reason for the escalation.",
                    }
                },
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "end_call",
            "description": (
                "End the call politely once the customer is done (they said "
                "goodbye or all questions are answered)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "One-line summary of what the call covered.",
                    }
                },
                "required": ["summary"],
            },
        },
    },
]


# ------------------------------------------------------------------ flow state

@dataclass
class CallFlow:
    """Mutable call state owned by a session, mutated only by tool calls."""

    stage: str = "greeting"          # greeting|identity|verified|service|escalated|ended
    verified_user: dict | None = None
    outcome_hint: str | None = None  # completed|escalated|abandoned


@dataclass
class ToolCallRecord:
    name: str
    arguments: dict
    result: dict
    ok: bool
    at: str  # ISO timestamp


# ---------------------------------------------------------------- name match

def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", name.lower()).strip()


def _match_user(rows: list, query: str) -> Any | None:
    """Deterministic fuzzy match: exact > first-name > similarity ratio."""
    nq = _normalize(query)
    if not nq:
        return None
    best, best_score = None, 0.0
    for row in rows:
        full = _normalize(row["full_name"])
        if nq == full:
            return row
        score = difflib.SequenceMatcher(None, nq, full).ratio()
        nq_first = nq.split()[0]
        full_parts = full.split()
        if full_parts and nq_first == full_parts[0]:
            score = max(score, 0.85)  # unique-ish first-name match
        if score > best_score:
            best, best_score = row, score
    return best if best_score >= 0.8 else None


def _public_account(row) -> dict:
    return {
        "id": row["id"],
        "full_name": row["full_name"],
        "email": row["email"],
        "phone": row["phone"],
        "balance_usd": f"${row['balance']:,.2f}",
        "last_order": row["last_order"],
        "last_order_date": row["last_order_date"],
        "member_since": row["member_since"],
    }


# ----------------------------------------------------------------- execution

async def execute_tool(
    db, flow: CallFlow, name: str, arguments: dict
) -> tuple[dict, bool]:
    """Execute one tool call. Returns (result_dict, ok).

    ``db`` is an open aiosqlite connection; ``flow`` is the session's CallFlow.
    All policy decisions happen here, never in the prompt.
    """
    ok = True
    if name == "lookup_user":
        full_name = str(arguments.get("full_name") or "").strip()
        if not full_name:
            return {"error": "full_name is required."}, False
        users = await repo.fetch_users(db)
        row = _match_user(users, full_name)
        if row is None:
            ok = False
            return (
                {
                    "found": False,
                    "message": (
                        "No account matches that name. Ask the customer to repeat "
                        "or spell their full name; after two failed tries offer a "
                        "human agent."
                    ),
                },
                ok,
            )
        flow.verified_user = {"id": row["id"], "full_name": row["full_name"]}
        flow.stage = "verified"
        return {"found": True, "verified": True, "account": _public_account(row)}, ok

    if name == "get_account_info":
        if flow.verified_user is None:
            ok = False
            return (
                {
                    "error": "NOT_VERIFIED",
                    "message": (
                        "The customer is not verified yet. Ask for their full name "
                        "and call lookup_user first."
                    ),
                },
                ok,
            )
        row = await repo.fetch_user(db, flow.verified_user["id"])
        if row is None:
            return {"error": "Account is no longer available."}, False
        if flow.stage in ("verified", "identity", "greeting"):
            flow.stage = "service"
        return {"account": _public_account(row)}, ok

    if name == "escalate_to_human":
        flow.stage = "escalated"
        flow.outcome_hint = "escalated"
        return (
            {
                "status": "escalation_requested",
                "message": (
                    "A human agent has been paged and will join shortly. Wrap up "
                    "warmly and let the customer know someone will be with them."
                ),
            },
            ok,
        )

    if name == "end_call":
        flow.stage = "ended"
        flow.outcome_hint = "completed"
        return (
            {
                "status": "ended",
                "message": "The call has ended. Say a short, warm goodbye.",
            },
            ok,
        )

    log.warning("LLM requested unknown tool %r", name)
    return {"error": f"Unknown tool '{name}'."}, False
