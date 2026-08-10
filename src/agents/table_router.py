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
from src.datasource import introspect, matching, notes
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


def _line(table: Table) -> str:
    """Everything about a table a question could match: name, columns, comment."""
    return f"{table.name} {' '.join(c.name for c in table.columns)} {table.comment}"


def by_words(snapshot, clean_query: str, previous: list[str] | None = None) -> TableRoute | None:
    """Route without a model, or None when the words do not decide it.

    This is the whole point of describing the tables. Once each line carries the
    words a question uses, counting shared rare words picks the same tables a
    model does -- measured at 6 of 6 against a 2.24 GB embedding model's 6 of 6
    and an undescribed schema's 0 of 6.

    It refuses far more readily than it answers. A wrong route is the most
    expensive mistake in the pipeline: the SQL agent is handed tables that
    cannot answer the question and says so confidently. So the words must
    explain most of what was asked (`ROUTE_MIN_COVERAGE`) before this returns
    anything at all; anything less falls through to the model, which is what
    ran before and still reads the notes.
    """
    if not agents_settings.ROUTE_BY_WORDS or not snapshot.tables:
        return None

    asked = matching.words(clean_query)
    vocabularies = [matching.words(_line(t)) for t in snapshot.tables]
    ranked = matching.rank(asked, vocabularies)
    if not ranked:
        return None

    top = ranked[: agents_settings.MAX_ROUTED_TABLES]
    best = top[0][0]
    # Coverage alone is not enough: a question whose only nameable word is one
    # every table shares -- `name`, `id`, `date` -- explains 100% of itself and
    # decides nothing. A word is worth `1 / tables containing it`, so this floor
    # says at least one match has to be genuinely distinctive.
    if best < agents_settings.ROUTE_MIN_SCORE:
        log.info("no distinctive word in %r; asking the model", clean_query)
        return None
    # Everything close to the winner, not just the winner: "which clients
    # ordered most" is two tables, and one of them alone answers nothing.
    chosen = [i for score, i in top if score >= best * agents_settings.ROUTE_NEAR_RATIO]

    explained = matching.coverage(asked, [vocabularies[i] for i in chosen], vocabularies)
    if explained < agents_settings.ROUTE_MIN_COVERAGE:
        log.info("words explained %.0f%% of %r; asking the model", explained * 100, clean_query)
        return None

    tables = introspect.expand_with_foreign_keys(
        snapshot.tables,
        [snapshot.tables[i] for i in chosen],
        limit=agents_settings.MAX_ROUTED_TABLES,
    )

    # A follow-up must not quietly change which tables answer a subject. That is
    # how "you have 9 bonus packages" is followed by "you have none": the same
    # question reaching a different table, with neither answer aware of the
    # other. The model router is given `<previous_tables>` and keeps the thread;
    # words have no memory, so when they lead somewhere else this steps aside
    # rather than deciding. A genuine change of subject costs one model call,
    # which is the right price for the one case that can contradict itself.
    if previous and not ({t.name for t in tables} & set(previous)):
        log.info("words routed away from %s; asking the model", previous)
        return None

    return TableRoute(
        tables=tables,
        reason=f"matched on words ({explained:.0%} of the question)",
        by_words=True,
    )


def choose(
    ctx: ChatContext, snapshot, clean_query: str, allow_words: bool = True
) -> TableRoute:
    """Return the tables to describe to the SQL agent.

    Never raises for a routing failure: an unparseable answer yields an empty
    route, which the caller reports as "I don't have that information" -- the
    same outcome as the model saying so itself.

    `allow_words=False` forces the model. The caller sets it after a word route
    produced tables the SQL agent could not answer from -- see `chat/service.py`.
    """
    # A question whose words already name their tables does not need a model to
    # be told so. This is the one call the pipeline can skip outright.
    if allow_words and (fast := by_words(snapshot, clean_query, ctx.last_tables())) is not None:
        log.info("routed by words to %s", fast.names)
        return fast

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
