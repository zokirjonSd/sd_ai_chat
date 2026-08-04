"""Agent 3 -- turn raw rows into a natural answer, without leaking system details."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from config import settings
from prompts import RESPONDER_SYSTEM, build_user_turn

from . import base

FALLBACK_EMPTY = "I couldn't find any information matching your request."
FALLBACK_ERROR = "Sorry, I couldn't put that together right now. Please try again."

# Rule 3 says "never show system IDs". Prompt instructions are best-effort;
# dropping the columns before they reach the model is not.
_ID_COLUMN_RE = re.compile(r"^(id|.*_id|uuid|.*_uuid|guid)$", re.I)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return "<binary>"
    return value


def strip_identifiers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop ID-ish columns and normalise values for JSON serialisation."""
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        cleaned.append(
            {
                key: _jsonable(value)
                for key, value in row.items()
                if not _ID_COLUMN_RE.match(key)
            }
        )
    return [row for row in cleaned if row]


def respond(user_question: str, rows: list[dict[str, Any]]) -> str:
    """Answer the user's original question from the result rows alone."""
    safe_rows = strip_identifiers(rows)
    if not safe_rows:
        return FALLBACK_EMPTY

    raw_data = json.dumps(safe_rows, ensure_ascii=False, default=str)

    try:
        answer = base.call(
            model=settings.responder_model,
            system=base.cached_system(RESPONDER_SYSTEM),
            user_content=build_user_turn(user_question, raw_data),
            max_tokens=4096,
            effort=settings.responder_effort,
        )
    except base.AgentRefusal:
        return FALLBACK_ERROR

    return answer or FALLBACK_ERROR
