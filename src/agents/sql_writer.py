"""Agent 3 -- natural language to a read-only MySQL SELECT.

Sees the cleaned question and the schema, never the raw user text. Everything it
produces goes through `datasource.sql_guard.validate()` before it is returned.
"""

from __future__ import annotations

from src.agents import base, prompts
from src.agents.config import agents_settings
from src.agents.exceptions import NeedsLookup, SchemaCannotAnswer
from src.datasource import examples, notes, sql_guard
from src.datasource import lookup as datasource_lookup
from src.datasource.config import datasource_settings
from src.datasource.schemas import SafeQuery
from src.sessions.models import ChatContext


def build_system() -> str:
    """The cached prefix: rules only.

    The schema used to live here, which was right for a demo database and wrong
    for a real one -- a 319-table schema would be re-billed on every message and
    swamp the question. It moves to the user turn, where only the routed subset
    appears.
    """
    return prompts.render(
        prompts.SQL_WRITER,
        max_rows=str(datasource_settings.MAX_ROWS),
    )


def retry_block(failed_sql: str, error: str) -> str:
    """What the database said about the last attempt, for one more try.

    The error names tables and columns, so it is never shown to the user -- but
    the agent reading it already holds the schema, so it costs nothing to show
    it here and it is by far the most useful thing available: `ONLY_FULL_GROUP_BY`
    or "column x is ambiguous" says exactly what to change.
    """
    return (
        "<previous_attempt>\n"
        f"This SQL was rejected by the database:\n{failed_sql}\n\n"
        f"The database said:\n{error}\n\n"
        "Write a corrected query for the same question. Fix the specific fault "
        "named above rather than starting over, and do not repeat the query.\n"
        "</previous_attempt>\n\n"
    )


def build_user_content(
    ctx: ChatContext,
    clean_query: str,
    schema_block: str,
    retry: str = "",
    lookup: str = "",
) -> str:
    """The routed schema, worked examples, prior question/SQL pairs, then the question.

    Past SQL is the useful part of the history here -- it shows the model the
    joins and filters it already settled on, so a follow-up stays consistent.
    The worked examples do the same job for the *first* question of a session,
    which has no history to learn from and is where a wrong join path is most
    likely. Both go in the user turn: the system prompt is the cached prefix.
    """
    history = base.history_block(
        "recent_queries",
        [f"Q: {q}\nA: {sql}" for q, sql in ctx.recent_pairs()],
    )
    return (
        f"<schema>\n{schema_block}\n</schema>\n\n"
        f"{notes.block()}{examples.block(clean_query)}{history}{lookup}{retry}{clean_query}"
    )


def lookup_block(request, found: list[str]) -> str:
    """What that name really looks like in the column, for one more attempt."""
    if not found:
        return (
            f"<lookup_result>\n"
            f"Nothing in {request.table}.{request.column} resembles "
            f"{request.text!r}. Do not filter on it. Either answer without that "
            f"filter if the question still makes sense, or return the ERROR line.\n"
            f"</lookup_result>\n\n"
        )
    values = "\n".join(f"- {v}" for v in found)
    return (
        f"<lookup_result>\n"
        f"These are the real values in {request.table}.{request.column} matching "
        f"{request.text!r}:\n{values}\n\n"
        f"Use one of them exactly as written. Do not ask for another lookup.\n"
        f"</lookup_result>\n\n"
    )


def write_sql(
    ctx: ChatContext,
    clean_query: str,
    schema_block: str,
    retry: str = "",
    lookup: str = "",
    allow_lookup: bool = True,
) -> SafeQuery:
    """Generate SQL and hand back only what passes the deterministic validator.

    `retry` carries what the database said about a previous attempt, `lookup`
    what a column really contains. Either way the result goes through
    `sql_guard.validate()` exactly like a first attempt -- a second chance at
    being *right*, never at being allowed.

    Raises `NeedsLookup` when the agent asks what a value looks like before
    filtering on it. `allow_lookup=False` on the follow-up call, so a lookup can
    never answer itself with another lookup.
    """
    raw = base.call(
        ctx,
        system=build_system(),
        user=build_user_content(ctx, clean_query, schema_block, retry, lookup),
        max_tokens=2048,
        effort=agents_settings.SQL_EFFORT,
    )

    cleaned = sql_guard.strip_fences(raw)
    if cleaned.startswith(sql_guard.NO_DATA_SENTINEL):
        raise SchemaCannotAnswer

    if allow_lookup and (request := datasource_lookup.parse(cleaned)):
        raise NeedsLookup(request)

    return sql_guard.validate(raw, max_rows=datasource_settings.MAX_ROWS)
