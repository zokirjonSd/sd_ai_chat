"""Agent 3 -- natural language to a read-only MySQL SELECT.

Sees the cleaned question and the schema, never the raw user text. Everything it
produces goes through `datasource.sql_guard.validate()` before it is returned.
"""

from __future__ import annotations

from src.agents import base, prompts
from src.agents.config import agents_settings
from src.agents.exceptions import SchemaCannotAnswer
from src.datasource import examples, notes, sql_guard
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


def build_user_content(ctx: ChatContext, clean_query: str, schema_block: str) -> str:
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
        f"{notes.block()}{examples.block(clean_query)}{history}{clean_query}"
    )


def write_sql(ctx: ChatContext, clean_query: str, schema_block: str) -> SafeQuery:
    """Generate SQL and hand back only what passes the deterministic validator."""
    raw = base.call(
        ctx,
        system=build_system(),
        user=build_user_content(ctx, clean_query, schema_block),
        max_tokens=2048,
        effort=agents_settings.SQL_EFFORT,
    )

    if sql_guard.strip_fences(raw).startswith(sql_guard.NO_DATA_SENTINEL):
        raise SchemaCannotAnswer

    return sql_guard.validate(raw, max_rows=datasource_settings.MAX_ROWS)
