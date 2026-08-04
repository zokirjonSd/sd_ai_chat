"""Agent 2 -- natural language to a read-only PostgreSQL SELECT."""

from __future__ import annotations

from functools import lru_cache

import prompts
import sql_guard
from config import settings
from schema import load_schema

from . import base


class SchemaCannotAnswer(RuntimeError):
    """The model reported the question is unanswerable from the provided schema."""


@lru_cache(maxsize=1)
def _system_prompt() -> str:
    return prompts.render(
        prompts.SQL_SYSTEM_TEMPLATE,
        max_rows=str(settings.max_rows),
        schema_and_examples=load_schema(),
    )


def write_sql(clean_query: str) -> sql_guard.SafeQuery:
    """Generate SQL and hand back only what passes the deterministic validator."""
    raw = base.call(
        model=settings.sql_model,
        system=base.cached_system(_system_prompt()),
        user_content=clean_query,
        max_tokens=2048,
        effort=settings.sql_effort,
    )

    if sql_guard.strip_fences(raw).startswith(sql_guard.NO_DATA_SENTINEL):
        raise SchemaCannotAnswer(clean_query)

    return sql_guard.validate(raw, max_rows=settings.max_rows)
