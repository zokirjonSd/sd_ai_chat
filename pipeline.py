"""Orchestrates the three agents: guard -> sql_writer -> responder."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import db
import sql_guard
from agents import guard, responder, sql_writer

log = logging.getLogger(__name__)

NO_SCHEMA_MATCH = (
    "I don't have that information available. Could you rephrase, or ask about "
    "something else?"
)
GENERIC_ERROR = "Sorry, something went wrong on our side. Please try again."


@dataclass
class Result:
    """What the caller gets back. `answer` is the only user-facing field."""

    answer: str
    blocked: bool = False
    verdict: guard.Verdict | None = None
    sql: str | None = None
    row_count: int = 0
    rows: list[dict[str, Any]] = field(default_factory=list)


def ask(user_input: str) -> Result:
    # 1. Firewall / intent analysis. Fails closed.
    verdict = guard.analyze(user_input)
    if not verdict.is_safe:
        return Result(answer=verdict.refusal_message, blocked=True, verdict=verdict)

    # 2. Natural language -> validated read-only SQL.
    try:
        safe = sql_writer.write_sql(verdict.clean_query)
    except sql_writer.SchemaCannotAnswer:
        return Result(answer=NO_SCHEMA_MATCH, verdict=verdict)
    except sql_guard.UnsafeSQLError as exc:
        # Never surface the reason -- it describes the schema and the filter.
        log.warning("generated SQL rejected: %s", exc)
        return Result(answer=NO_SCHEMA_MATCH, verdict=verdict, blocked=True)
    except Exception:
        log.exception("sql agent failed")
        return Result(answer=GENERIC_ERROR, verdict=verdict)

    # 3. Execute against a read-only connection.
    try:
        rows = db.run_select(safe.sql)
    except db.DatabaseUnavailable:
        raise
    except Exception:
        log.exception("query execution failed")
        return Result(answer=GENERIC_ERROR, verdict=verdict, sql=safe.sql)

    # 4. Rows -> natural language, IDs stripped before the model sees them.
    answer = responder.respond(user_input, rows)
    return Result(
        answer=answer,
        verdict=verdict,
        sql=safe.sql,
        row_count=len(rows),
        rows=rows,
    )
