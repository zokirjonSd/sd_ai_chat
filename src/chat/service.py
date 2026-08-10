"""The pipeline: guard -> sql_writer -> execute -> responder.

This is the only place the four steps are wired together. Each step is handed
strictly less than the one before it -- see the trust table in CLAUDE.md.
"""

from __future__ import annotations

import logging

from src import providers
from src.agents import guard, responder, schema_describer, sql_writer, table_router
from src.agents.exceptions import NeedsLookup, SchemaCannotAnswer
from src.agents.schemas import Verdict
from src.chat import journal
from src.chat.constants import (
    GENERIC_ERROR,
    NEXT_PAGE_LABEL,
    NO_DATABASE,
    NO_SCHEMA_MATCH,
    NOTHING_TO_CONTINUE,
    SCHEMA_CHANGED,
    Stage,
)
from src.chat.schemas import TurnResult
from src.datasource import lookup, memory, schema_cache, sql_guard
from src.datasource import service as datasource_service
from src.datasource.config import datasource_settings
from src.datasource.exceptions import (
    DatabaseUnavailable,
    QueryFailed,
    SchemaOutOfDate,
    UnsafeSQLError,
)
from src.datasource.schemas import SafeQuery
from src.sessions.models import ChatContext, Page, Turn

log = logging.getLogger(__name__)

# Everything the one corrective attempt can fail with. Listed rather than caught
# broadly: a bug in the retry path should still surface as a bug.
_RETRY_FAILURES = (
    QueryFailed,
    SchemaOutOfDate,
    DatabaseUnavailable,
    UnsafeSQLError,
    SchemaCannotAnswer,
    providers.ProviderError,
)


def ask(ctx: ChatContext, user_input: str) -> TurnResult:
    """Run one message end to end. Never raises for an ordinary failure."""
    record = journal.begin(ctx, user_input)
    result = _run(ctx, user_input, record)
    journal.write(record, result)
    return result


def _run(ctx: ChatContext, user_input: str, record: dict) -> TurnResult:
    """The pipeline itself. Split from `ask` so every exit is still journalled."""

    # 1. Firewall / intent analysis. Fails closed. Also resolves follow-ups
    #    like "and last month?" into a standalone question.
    try:
        with journal.timed(record, "guard"):
            verdict = guard.analyze(ctx, user_input)
    except providers.ProviderRateLimited as exc:
        # Recoverable by waiting, so not a setup_error -- no need to send the
        # user back through the wizard.
        return TurnResult(answer=exc.message, stage=Stage.GUARD)
    except providers.ProviderAuthError as exc:
        return TurnResult(answer=exc.message, stage=Stage.GUARD, setup_error=exc.message)
    except providers.ProviderError as exc:
        # The guard re-raises anything that stopped it reaching a verdict.
        log.warning("guard could not run: %s", exc.message)
        return TurnResult(answer=exc.message, stage=Stage.GUARD, setup_error=exc.message)

    if verdict.is_chat:
        # A greeting, or "who are you". No data is involved, so nothing below
        # this line runs -- no routing, no SQL, no database round trip. It is
        # still remembered: a reply that offered something ("shall I show the
        # top months instead?") is what makes the next "yes" mean anything.
        ctx.record(
            Turn(
                question=verdict.clean_query,
                sql=None,
                row_count=0,
                answer=verdict.message,
                display=user_input,
            )
        )
        return TurnResult(answer=verdict.message, stage=Stage.DONE, verdict=verdict)

    if verdict.is_more:
        return next_page(ctx, verdict=verdict, record=record)

    if verdict.is_blocked:
        return TurnResult(answer=verdict.message, blocked=True, stage=Stage.GUARD, verdict=verdict)

    # One schema for the whole app, re-read when it ages out. `current()` never
    # raises: a refresh failure falls back to the previous snapshot.
    snapshot = schema_cache.current()
    if not snapshot.ready:
        return TurnResult(answer=NO_DATABASE, stage=Stage.ROUTE, verdict=verdict)

    # Once per schema, not per question: give every table a line of words in the
    # language questions are asked in. `d0_order` and "savdo" share nothing, so
    # without this the catalog is unsearchable by anything but a model. Costs one
    # call the first time a new schema is seen, then nothing.
    #
    # It runs here rather than at startup because it needs a key, and keys
    # arrive with a user. The first question after a migration pays for it.
    if schema_describer.ensure(ctx, snapshot):
        schema_cache.invalidate()
        snapshot = schema_cache.current()

    # Asked before? Then which tables and what SQL were both decided already,
    # and those are the two calls worth skipping -- 98% of a question's time is
    # spent waiting for a model, and these are half of it.
    if (hit := _remembered(verdict.clean_query, record)) is not None:
        safe, table_names, rows = hit
    else:
        generated = _generate(ctx, user_input, verdict, snapshot, record)
        if isinstance(generated, TurnResult):
            return generated  # a failure already turned into an answer
        safe, table_names, rows = generated

    total = _total_rows(safe, rows, offset=0)
    with journal.timed(record, "respond"):
        answer = responder.respond(ctx, user_input, rows, shown=len(rows), total=total, offset=0)

    # Only a query that ran and returned something is worth repeating.
    if rows:
        memory.remember(verdict.clean_query, safe.sql, table_names)

    ctx.record(
        Turn(
            question=verdict.clean_query,
            sql=safe.sql,
            row_count=len(rows),
            answer=answer,
            tables=table_names,
            display=user_input,
        )
    )
    ctx.last_page = Page(
        question=verdict.clean_query,
        sql=safe.sql,
        offset=0,
        page_size=len(rows),
        total=total,
    )
    return TurnResult(
        answer=answer,
        verdict=verdict,
        sql=safe.sql,
        row_count=len(rows),
        total=total,
        rows=rows,
        tables=table_names,
    )


def _remembered(clean_query: str, record: dict):
    """Run the query this exact question ran before, or None to work it out.

    A stale entry costs nothing but the attempt: the stored SQL is validated
    again like any other, and anything that stops it running drops it from the
    file and falls back to the full pipeline.
    """
    found = memory.recall(clean_query)
    if found is None:
        return None
    try:
        safe = sql_guard.validate(found.sql, max_rows=datasource_settings.MAX_ROWS)
        with journal.timed(record, "execute"):
            rows = _execute(safe.sql)
    except (UnsafeSQLError, QueryFailed, SchemaOutOfDate, DatabaseUnavailable) as exc:
        log.info("a remembered query no longer runs (%s); working it out again", exc)
        memory.forget(found.question)
        return None
    record["from_memory"] = True
    log.info("answered from memory: %r", clean_query)
    return safe, found.tables, rows


def _generate(ctx: ChatContext, user_input: str, verdict, snapshot, record, allow_words=True):
    """Route, write SQL and run it. Returns a `TurnResult` on failure.

    Calls itself once with `allow_words=False` when a word route turns out to be
    unanswerable -- see the `SchemaCannotAnswer` branch. Once only: the second
    pass has no word route to fall back from.
    """
    # 2. Pick the tables this question needs. The SQL agent sees only these --
    #    describing a whole database on every message is neither affordable nor
    #    accurate, and asking the user to choose is asking the wrong person.
    try:
        with journal.timed(record, "route"):
            route = table_router.choose(ctx, snapshot, verdict.clean_query, allow_words)
    except providers.ProviderRateLimited as exc:
        return TurnResult(answer=exc.message, stage=Stage.ROUTE, verdict=verdict)
    except providers.ProviderError as exc:
        log.warning("table router failed: %s", exc.message)
        return TurnResult(answer=exc.message, stage=Stage.ROUTE, setup_error=exc.message)

    if not route.found:
        # The question sounded like data but nothing in the schema answers it.
        # Let the answering agent say so in the user's own language rather than
        # returning a fixed English sentence.
        log.info("no tables matched %r: %s", verdict.clean_query, route.reason)
        answer = responder.respond(ctx, user_input, [])
        ctx.record(
            Turn(
                question=verdict.clean_query,
                sql=None,
                row_count=0,
                answer=answer,
                display=user_input,
            )
        )
        return TurnResult(answer=answer, stage=Stage.ROUTE, verdict=verdict)

    record["routed_by"] = "words" if route.by_words else "model"
    log.info("routed to %s (%s)", route.names, route.reason)
    schema_block = table_router.render_schema(route.tables)

    # 3. Cleaned question + routed schema -> validated read-only SQL.
    try:
        with journal.timed(record, "sql"):
            try:
                safe = sql_writer.write_sql(ctx, verdict.clean_query, schema_block)
            except NeedsLookup as asked:
                # The agent would rather see what a name looks like in the column
                # than guess it. "Pryamoy pradaja" against `Прямой прадажа` used
                # to come back as a confident "there is nothing".
                #
                # It asked; it did not write the query. The SELECT is built in
                # code from a table this question was already routed to.
                record["lookup"] = f"{asked.request.table}.{asked.request.column}"
                found = lookup.values(schema_cache.dsn(), route.tables, asked.request)
                safe = sql_writer.write_sql(
                    ctx,
                    verdict.clean_query,
                    schema_block,
                    lookup=sql_writer.lookup_block(asked.request, found),
                    allow_lookup=False,
                )
    except SchemaCannotAnswer:
        # The words routed somewhere the question cannot be answered from, and
        # the SQL agent is the only thing that can tell. "Qarshi shahar nechta
        # klient bor?" matched `shahar` and reached the city tables without
        # `d0_client`, because the word for client the user typed -- `klient` --
        # is not one of the words that table is described by.
        #
        # No threshold can catch that: a content word the schema does not know
        # looks exactly like a filler word it will never know. So the shortcut
        # is checked by its result rather than by its confidence, and a failure
        # buys the model call it tried to save.
        if route.by_words:
            log.info("word routing could not answer %r; asking the model", verdict.clean_query)
            record["words_missed"] = route.names
            return _generate(ctx, user_input, verdict, snapshot, record, allow_words=False)
        return TurnResult(answer=NO_SCHEMA_MATCH, stage=Stage.SQL, verdict=verdict)
    except UnsafeSQLError as exc:
        # Never surface the reason -- it describes the schema and the filter.
        log.warning("generated SQL rejected: %s", exc.message)
        return TurnResult(answer=NO_SCHEMA_MATCH, blocked=True, stage=Stage.SQL, verdict=verdict)
    except providers.ProviderRateLimited as exc:
        return TurnResult(answer=exc.message, stage=Stage.SQL, verdict=verdict)
    except providers.ProviderAuthError as exc:
        return TurnResult(answer=exc.message, stage=Stage.SQL, setup_error=exc.message)
    except providers.ProviderError:
        log.exception("sql agent failed")
        return TurnResult(answer=GENERIC_ERROR, stage=Stage.SQL, verdict=verdict)

    # 4. Execute against a read-only connection. A query the database rejects on
    #    its own terms gets exactly one more attempt, with the error handed back
    #    to the agent that wrote it.
    try:
        with journal.timed(record, "execute"):
            rows = _execute(safe.sql)
    except QueryFailed as first:
        # `ONLY_FULL_GROUP_BY`, an ambiguous column after a join, a function this
        # server does not have -- the ordinary mistakes a model makes writing
        # SQL, and ones it can nearly always fix when told which. The error goes
        # to the agent, never to the user: it names tables and columns.
        #
        # Exactly once. A model that cannot fix it on the second look does not
        # fix it on the fifth, and each attempt is a call the user waits for.
        log.info("generated SQL was rejected, retrying once: %s", first.message)
        record["retried"] = True
        try:
            with journal.timed(record, "sql_retry"):
                safe = sql_writer.write_sql(
                    ctx,
                    verdict.clean_query,
                    schema_block,
                    retry=sql_writer.retry_block(safe.sql, first.message),
                )
            with journal.timed(record, "execute_retry"):
                rows = _execute(safe.sql)
        except _RETRY_FAILURES as second:
            log.warning("the corrected query did not run either: %s", second)
            return TurnResult(
                answer=NO_SCHEMA_MATCH, stage=Stage.EXECUTE, verdict=verdict, sql=safe.sql
            )
    except SchemaOutOfDate:
        # The database just told us the snapshot is wrong -- the most reliable
        # staleness signal there is. Drop it and let the user retry; answering
        # from a schema we now know to be wrong would be worse than saying so.
        log.info("schema changed under us; invalidating the snapshot")
        schema_cache.invalidate()
        return TurnResult(answer=SCHEMA_CHANGED, stage=Stage.EXECUTE, verdict=verdict, sql=safe.sql)
    except DatabaseUnavailable as exc:
        return TurnResult(
            answer=f"Couldn't reach the database: {exc.message}",
            stage=Stage.EXECUTE,
            verdict=verdict,
            sql=safe.sql,
            setup_error=exc.message,
        )

    return safe, route.names, rows


def _total_rows(safe: SafeQuery, rows: list[dict], offset: int) -> int | None:
    """How many rows the question has in all, not just on this page.

    Every answer says which slice it is, because nobody can know in advance how
    much a question will return. But a short page is already proof there is
    nothing behind it -- the total is what came before plus what is here, for
    free. Only a page that came back full says nothing about what follows, and
    that is the one case worth a COUNT.
    """
    if len(rows) < safe.truncated_to:
        return offset + len(rows)
    return datasource_service.count_rows(schema_cache.dsn(), sql_guard.count_query(safe))


def _execute(sql: str) -> list[dict]:
    """Run the validated query. Split out so tests can intercept it by name."""
    return datasource_service.run_select(schema_cache.dsn(), sql)


def next_page(
    ctx: ChatContext, verdict: Verdict | None = None, record: dict | None = None
) -> TurnResult:
    """Continue the previous list.

    Reached two ways: the user asks in words and the guard returns MORE, or they
    press the button and `/api/chat/more` calls this directly. Either way no
    routing and no SQL generation happens -- the stored query is re-run at the
    next offset, so continuing a list costs one model call instead of three.

    `record` arrives only from `ask`, which journals the turn itself. The button
    path has no record, so this opens and writes its own.
    """
    if record is None:
        own = journal.begin(ctx, NEXT_PAGE_LABEL, kind="more")
        result = _paginate(ctx, verdict, own)
        journal.write(own, result)
        return result
    return _paginate(ctx, verdict, record)


def _paginate(ctx: ChatContext, verdict: Verdict | None, record: dict) -> TurnResult:
    page = ctx.last_page
    if page is None:
        return TurnResult(answer=NOTHING_TO_CONTINUE, stage=Stage.GUARD, verdict=verdict)

    offset = page.offset + page.page_size
    if page.total is not None and offset >= page.total:
        return TurnResult(
            answer=responder.respond(
                ctx, page.question, [], shown=0, total=page.total, offset=offset
            ),
            stage=Stage.DONE,
            verdict=verdict,
            total=page.total,
            offset=page.offset,
        )

    query = SafeQuery(sql=page.sql, truncated_to=datasource_settings.MAX_ROWS)
    sql = sql_guard.page(query, datasource_settings.MAX_ROWS, offset)
    log.info("next page: offset=%d of %s", offset, page.total)

    try:
        with journal.timed(record, "execute"):
            rows = _execute(sql)
    except QueryFailed as exc:
        # No retry here: nothing was regenerated, so there is nothing to correct.
        # This query ran a moment ago, so a rejection now means the database
        # moved under it.
        log.warning("the stored query stopped running: %s", exc.message)
        return TurnResult(answer=SCHEMA_CHANGED, stage=Stage.EXECUTE, verdict=verdict, sql=sql)
    except SchemaOutOfDate:
        schema_cache.invalidate()
        return TurnResult(answer=SCHEMA_CHANGED, stage=Stage.EXECUTE, verdict=verdict, sql=sql)
    except DatabaseUnavailable as exc:
        return TurnResult(
            answer=f"Couldn't reach the database: {exc.message}",
            stage=Stage.EXECUTE,
            verdict=verdict,
            setup_error=exc.message,
        )

    total = page.total if page.total is not None else _total_rows(query, rows, offset)
    with journal.timed(record, "respond"):
        answer = responder.respond(
            ctx, page.question, rows, shown=len(rows), total=total, offset=offset
        )
    ctx.record(
        Turn(
            question=page.question,
            sql=page.sql,
            row_count=len(rows),
            answer=answer,
            display=NEXT_PAGE_LABEL,
        )
    )
    ctx.last_page = Page(
        question=page.question,
        sql=page.sql,
        offset=offset,
        page_size=len(rows),
        total=total,
    )
    return TurnResult(
        answer=answer,
        verdict=verdict,
        sql=sql,
        row_count=len(rows),
        total=total,
        offset=offset,
        rows=rows,
    )
