"""Agent 2a -- pick the tables a question needs.

Exists because a real database is too big to describe on every message. The
dump this was built against has 319 tables and 4,043 columns: rendering all of
their DDL is roughly 50k tokens *per message*, and asking the person at the
keyboard to tick the right 10 boxes pushes an internal token budget onto someone
who has no way to know the answer.

So the schema is split in two:

- a **catalog** -- one line per table, names only, ~11k tokens for 319 tables.
  Stable for the session, so it sits in this agent's cached prefix.
- the **full DDL** of whichever handful of tables this agent names, which is all
  Agent 2 ever sees.

Whatever comes back is checked against the catalog and expanded one foreign-key
hop, so a join through a table the model forgot to mention still works.
"""

from __future__ import annotations

import json
import logging

from src import providers
from src.agents import base, prompts
from src.agents.config import agents_settings
from src.agents.constants import ROUTE_SCHEMA
from src.agents.schemas import TableRoute
from src.datasource import introspect, notes
from src.datasource.schemas import Table
from src.sessions.models import ChatContext

log = logging.getLogger(__name__)


def build_user_content(ctx: ChatContext, clean_query: str) -> str:
    history = base.history_block(
        "conversation_history",
        [f"{i}. {q}" for i, q in enumerate(ctx.recent_questions(), 1)],
    )
    # Where the previous answer came from. Routing each question from scratch
    # is how "you have 9 bonus packages" is followed by "you have none": the
    # same subject reached a different table, and neither answer knows about
    # the other.
    previous = ctx.last_tables()
    seen = f"<previous_tables>\n{', '.join(previous)}\n</previous_tables>\n\n" if previous else ""

    # Notes go in the user turn, not the system prompt: the catalog in the
    # system prompt is the cached prefix, and editing a note must not re-bill it.
    return f"{notes.block()}{seen}{history}{clean_query}"


def choose(ctx: ChatContext, snapshot, clean_query: str) -> TableRoute:
    """Return the tables to describe to the SQL agent.

    Never raises for a routing failure: an unparseable answer yields an empty
    route, which the caller reports as "I don't have that information" -- the
    same outcome as the model saying so itself.
    """
    # Keyed by both forms. A model handed `orders` will sometimes answer
    # `mydb.orders`; discarding that as invented would silently lose the table
    # and report "no matching tables" for a question that had one.
    by_name = {}
    for table in snapshot.tables:
        by_name[table.name.lower()] = table
        by_name[table.key.lower()] = table

    try:
        raw = base.call(
            ctx,
            system=prompts.render(prompts.TABLE_ROUTER, catalog=snapshot.catalog_text),
            user=build_user_content(ctx, clean_query),
            max_tokens=1024,
            effort=agents_settings.ROUTER_EFFORT,
            json_schema=ROUTE_SCHEMA,
        )
        data = json.loads(raw)
    except providers.ProviderError:
        raise  # a key/quota problem is not "no matching tables"
    except (json.JSONDecodeError, TypeError):
        log.warning("table router returned unparseable output")
        return TableRoute(tables=[], reason="router output could not be parsed")

    if not isinstance(data, dict):
        return TableRoute(tables=[], reason="router output was not an object")

    # Names the model invented are dropped rather than passed on -- they would
    # become a table the SQL agent is told exists and cannot query.
    named = [n for n in (data.get("tables") or []) if isinstance(n, str)]
    keys = dict.fromkeys(n.strip().strip("`").lower() for n in named)
    chosen, seen = [], set()
    for k in keys:
        table = by_name.get(k)
        if table is not None and table.key not in seen:
            seen.add(table.key)
            chosen.append(table)
    if invented := [k for k in keys if k not in by_name]:
        log.info("table router named %d unknown table(s): %s", len(invented), invented[:5])

    if not chosen:
        return TableRoute(tables=[], reason=str(data.get("reason") or "no tables matched"))

    expanded = introspect.expand_with_foreign_keys(
        snapshot.tables, chosen, limit=agents_settings.MAX_ROUTED_TABLES
    )
    return TableRoute(tables=expanded, reason=str(data.get("reason") or ""))


def render_schema(tables: list[Table]) -> str:
    """The schema block the SQL agent receives: full DDL for the routed tables."""
    return introspect.render(tables)
