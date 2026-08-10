"""Agent 3 -- turn result rows into a natural answer, without leaking internals.

Sees the current question and the current rows, nothing else: no SQL, no schema,
no history. Replaying earlier rows here would put stale figures next to fresh
ones with nothing to distinguish them.

**The model writes the sentence; this module draws the table.** It used to be
handed all 200 rows and asked to re-type them as Markdown -- ~5,600 tokens in
and ~4,000 out, the largest item on the bill and the slowest step in the app,
because output is generated one token at a time. It is also where quiet
transcription and rounding errors came from: every figure passed through a
language model on its way to the screen.

Now the model sees a sample, writes the prose, and `render_result()` builds the
table from the *full* result set in code. Figures no longer pass through a model
at all. The cost is that the model can no longer decide which columns matter --
but the SQL agent is already told to select only what was asked, so that
decision was made one step earlier.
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


# A result this small reads better inside the sentence than under it. One name,
# one number, a yes and a date -- drawing a table around three cells is noise,
# and the model already has them.
_INLINE_CELLS = 3

# A single cell is a column of a table, not a document. A long free-text field
# would otherwise push the real columns off the side of the screen.
_MAX_CELL_CHARS = 200

# Below this, an integer is far more likely to be a year or a count someone
# reads aloud than money. `2024` must not render as `2,024`.
_GROUP_INTS_FROM = 10_000


def _cell(value: Any) -> str:
    """One value as display text: grouped, rounded, and safe inside a table."""
    if value is None:
        return "—"
    if isinstance(value, bool):  # before int -- bool is a subclass of it
        return str(value)
    if isinstance(value, float):
        rounded = round(value, 2)
        if rounded == int(rounded):
            return f"{int(rounded):,}"
        return f"{rounded:,.2f}"
    if isinstance(value, int):
        return f"{value:,}" if abs(value) >= _GROUP_INTS_FROM else str(value)

    # A newline ends a row, so it cannot survive as data. Collapsed rather than
    # dropped: the text stays readable.
    text = " ".join(str(value).split())
    if len(text) > _MAX_CELL_CHARS:
        text = text[: _MAX_CELL_CHARS - 1].rstrip() + "…"
    return text or "—"


def _table_cell(value: Any) -> str:
    """As `_cell`, with the one character a table row cannot contain escaped.

    Only inside a table: in a bullet list a pipe is an ordinary character, and
    escaping it there would print the backslash.
    """
    return _cell(value).replace("|", r"\|")


def _header(name: str) -> str:
    """A column name as a business word. `full_name` -> `Full name`."""
    return name.replace("_", " ").strip().capitalize() or name


def _columns(rows: list[dict[str, Any]]) -> list[str]:
    """Every key, in the order the query returned them.

    Built across all rows rather than from the first: a ragged result would
    otherwise silently lose whichever column the first row happened to omit.
    """
    seen: dict[str, None] = {}
    for row in rows:
        for key in row:
            seen.setdefault(key, None)
    return list(seen)


def render_result(rows: list[dict[str, Any]]) -> str:
    """The full result as Markdown, or "" when the model should say it instead.

    Returns a pipe table, or a bullet list when there is only one column -- a
    single-column table is a border drawn around a list. Empty for a result
    small enough to belong in a sentence.
    """
    if not rows:
        return ""
    columns = _columns(rows)
    if not columns or len(rows) * len(columns) <= _INLINE_CELLS:
        return ""

    if len(columns) == 1:
        key = columns[0]
        return "\n".join(f"- {_cell(row.get(key))}" for row in rows)

    lines = [
        "| " + " | ".join(_header(c) for c in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    lines += ["| " + " | ".join(_table_cell(row.get(c)) for c in columns) + " |" for row in rows]
    return "\n".join(lines)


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
    table = render_result(safe_rows)

    # Only a sample goes to the model once the table is drawn here -- enough to
    # write an accurate sentence about the result, none of the cost of re-typing
    # it. When there is no table the result is three cells or fewer, so "all of
    # it" and "a sample" are the same thing.
    sample = safe_rows[: agents_settings.RESPONDER_SAMPLE_ROWS] if table else safe_rows
    # An empty result used to short-circuit to a canned English sentence. That
    # is exactly the case where a canned sentence is worst: someone who asked in
    # Uzbek gets told, in English, that nothing was found. The model says it in
    # their language for the cost of one short call.
    raw_data = json.dumps(sample, ensure_ascii=False, default=str)
    coverage = _coverage(shown, total, offset)
    table_note = _table_note(len(sample), len(safe_rows)) if table else ""

    try:
        sentence = base.call(
            ctx,
            system=prompts.RESPONDER,
            user=prompts.responder_user_turn(user_question, raw_data, coverage, table_note),
            max_tokens=1024,
            effort=agents_settings.RESPONDER_EFFORT,
        )
    except providers.ProviderError:
        sentence = ""

    if not sentence:
        # The rows are real and already formatted; losing them because the
        # prose failed would throw away the answer over its introduction.
        return table or (NO_ROWS_REPLY if not safe_rows else RESPONDER_ERROR_REPLY)
    return f"{sentence}\n\n{table}" if table else sentence


def _table_note(sample: int, whole: int) -> str:
    """Tell the model what it is holding, and that the table is not its job.

    Without this it writes "here are the 10 customers" over a table of 200, or
    re-types the sample underneath the real table.
    """
    seeing = f"You are shown {sample:,} of them as a sample." if sample < whole else ""
    return (
        f"A table of all {whole:,} result rows is added below your reply, "
        f"automatically and in full. {seeing} "
        "Write only the sentence that introduces it. Do not write the table."
    )
