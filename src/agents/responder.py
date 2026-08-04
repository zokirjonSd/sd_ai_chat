"""Agent 3 -- turn result rows into a natural answer, without leaking internals.

Sees the current question and the current rows, nothing else: no SQL, no schema,
no history. Replaying earlier rows here would put stale figures next to fresh
ones with nothing to distinguish them.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from src import providers
from src.agents import base, prompts
from src.agents.config import agents_settings
from src.agents.constants import NO_ROWS_REPLY, RESPONDER_ERROR_REPLY
from src.sessions.models import ChatContext

# The prompt says "never show system IDs". Prompt instructions are best-effort;
# dropping the columns before they reach the model is not.
_ID_COLUMN_RE = re.compile(r"^(id|.*_id|uuid|.*_uuid|guid)$", re.I)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return "<binary>"
    return value


def strip_identifiers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop ID-ish columns and normalise values for JSON serialisation.

    A row is never dropped, only ever narrowed. Dropping empties looked tidy
    until a join table came back -- every column an ID, every row emptied, and
    nine real rows reported to the user as "you have none". Losing a column is a
    presentation problem; losing a row is a false answer. When nothing survives,
    the original row is kept: the prompt still tells the model not to print raw
    IDs, and being unable to name a row beats denying it exists.
    """
    kept: list[dict[str, Any]] = []
    for row in rows:
        narrowed = {k: _jsonable(v) for k, v in row.items() if not _ID_COLUMN_RE.match(k)}
        kept.append(narrowed or {k: _jsonable(v) for k, v in row.items()})
    return kept


def _coverage(shown: int, total: int | None, offset: int) -> str:
    """One line telling the model which slice of the result it is looking at.

    Empty when there is nothing to qualify -- an unknown total, or a result that
    fits on one page. Saying "these are rows 1-7 of 7" adds noise, not accuracy.
    """
    if total is None:
        return ""
    if shown == 0:
        return f"There are no further rows; all {total:,} have already been shown."
    first, last = offset + 1, offset + shown
    if offset == 0 and last >= total:
        return ""
    return (
        f"These are rows {first:,}-{last:,} of {total:,} in total. "
        "Say so, and mention that the rest can be shown on request."
    )


def respond(
    ctx: ChatContext,
    user_question: str,
    rows: list[dict[str, Any]],
    *,
    shown: int = 0,
    total: int | None = None,
    offset: int = 0,
) -> str:
    """Answer the user's original question from the result rows alone.

    `shown`, `total` and `offset` describe which slice of the result this is.
    They matter because presenting 200 of 5,213 rows as though they were all of
    them is not a rounding error -- it is a wrong answer that reads as a
    confident one.
    """
    safe_rows = strip_identifiers(rows)
    # An empty result used to short-circuit to a canned English sentence. That
    # is exactly the case where a canned sentence is worst: someone who asked in
    # Uzbek gets told, in English, that nothing was found. The model says it in
    # their language for the cost of one short call.
    raw_data = json.dumps(safe_rows, ensure_ascii=False, default=str)
    coverage = _coverage(shown, total, offset)

    try:
        answer = base.call(
            ctx,
            system=prompts.RESPONDER,
            user=prompts.responder_user_turn(user_question, raw_data, coverage),
            max_tokens=4096,
            effort=agents_settings.RESPONDER_EFFORT,
        )
    except providers.ProviderError:
        return NO_ROWS_REPLY if not safe_rows else RESPONDER_ERROR_REPLY

    return answer or (NO_ROWS_REPLY if not safe_rows else RESPONDER_ERROR_REPLY)
