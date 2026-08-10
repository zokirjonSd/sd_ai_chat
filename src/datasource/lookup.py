"""What a value actually looks like in the database, before filtering on it.

The failure this exists for is the quietest one in the app. Someone asks about
"Pryamoy pradaja"; the column holds `Прямой прадажа` or `Pryamoy_pradaja_LLC`;
the SQL agent writes `WHERE NAME = 'Pryamoy pradaja'` and gets nothing back. The
answer is "there is nothing" -- confident, well-phrased, and wrong. `data/notes.md`
has a whole section written by hand to patch exactly this, one name at a time.

Vanna solves it by letting the model write an intermediate query and run it.
This does the same job without that: the model **asks** --

    LOOKUP: d0_client.NAME ~ pradaja

-- and the SELECT is built here, in code. Three things bound it:

1. **The table must be one the router already chose.** The lookup can only see
   what this question was already going to see, so it cannot become a way to
   explore the schema.
2. **The column must exist on that table.** Checked against the snapshot, not
   trusted from the model.
3. **The search text is filtered to a whitelist**, not escaped. A quote or a
   backslash is removed rather than escaped, so there is no escaping to get
   wrong -- and the result still goes through `sql_guard.validate()` like every
   other query.

Nothing the model wrote is executed. What comes back is a short list of distinct
values, handed to the SQL agent for one more attempt.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.datasource import service as datasource_service
from src.datasource import sql_guard
from src.datasource.config import datasource_settings
from src.datasource.constants import LOOKUP_RE, LOOKUP_SAFE_CHARS
from src.datasource.exceptions import DatabaseUnavailable, QueryFailed, SchemaOutOfDate
from src.datasource.schemas import Table

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LookupRequest:
    table: str
    column: str
    text: str


def parse(raw: str) -> LookupRequest | None:
    """Read a `LOOKUP:` line out of the agent's reply, or None."""
    found = LOOKUP_RE.search(raw)
    if not found:
        return None
    text = clean_text(found.group("text"))
    if not text:
        return None
    return LookupRequest(
        table=found.group("table").lower(),
        column=found.group("column").lower(),
        text=text,
    )


def clean_text(text: str) -> str:
    """The searchable part of what was asked for, and nothing else."""
    return LOOKUP_SAFE_CHARS.sub(" ", text).strip()[: datasource_settings.LOOKUP_MAX_CHARS]


def _resolve(tables: list[Table], request: LookupRequest) -> tuple[Table, str] | None:
    """The routed table and its real column name, or None if not permitted."""
    for table in tables:
        if request.table not in (table.name.lower(), table.key.lower()):
            continue
        for column in table.columns:
            if column.name.lower() == request.column:
                return table, column.name
        log.info("lookup named a column %r that %s does not have", request.column, table.name)
        return None
    log.info("lookup named %r, which was not routed for this question", request.table)
    return None


def build_sql(table: Table, column: str, text: str, limit: int) -> str:
    """The lookup query, assembled here rather than by a model.

    `text` has already been through `clean_text`, so it holds no quote and no
    backslash and cannot end the literal it sits in.
    """
    return (
        f"SELECT DISTINCT `{column}` FROM `{table.name}` "
        f"WHERE `{column}` LIKE '%{text}%' "
        f"ORDER BY `{column}` LIMIT {limit}"
    )


def values(dsn: str, tables: list[Table], request: LookupRequest) -> list[str]:
    """Distinct values matching the fragment. Empty on anything unexpected.

    Never raises: a lookup is a way to answer better, so failing to do one has
    to leave the turn exactly as it would have been without it.
    """
    resolved = _resolve(tables, request)
    if resolved is None:
        return []
    table, column = resolved

    limit = datasource_settings.LOOKUP_MAX_VALUES
    sql = build_sql(table, column, request.text, limit)
    try:
        # Belt and braces: this string was built here, but the validator is the
        # one place that decides what may run, and it stays that way.
        safe = sql_guard.validate(sql, max_rows=limit)
        rows = datasource_service.run_select(dsn, safe.sql)
    except (QueryFailed, SchemaOutOfDate, DatabaseUnavailable, sql_guard.UnsafeSQLError) as exc:
        log.info("lookup on %s.%s failed: %s", table.name, column, exc)
        return []

    found = [str(next(iter(row.values()))) for row in rows if row and next(iter(row.values()))]
    log.info("lookup %s.%s ~ %r found %d value(s)", table.name, column, request.text, len(found))
    return found
