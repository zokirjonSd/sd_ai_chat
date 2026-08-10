"""The app-wide schema snapshot.

Every session asks about the same database, so the schema is read once and
shared rather than per session. That is not only simpler -- it is what makes the
router's catalog worth caching: one set of bytes, identical for every user and
every message, so the provider serves it from cache instead of re-reading 10k
tokens each time.

The snapshot goes stale, because on a server the database keeps moving: a
migration lands, a table appears, a column is renamed. Two things refresh it:

- **age** -- anything older than `DB_SCHEMA_TTL_S` is re-read on next use;
- **a failed query** -- when the database itself says a column does not exist,
  that is the most reliable staleness signal there is (see `chat/service.py`).

A refresh that fails leaves the previous snapshot in place. A momentary blip
must not leave the chat with no schema at all.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

from src.datasource import descriptions, introspect, service
from src.datasource.config import datasource_settings
from src.datasource.exceptions import DatabaseUnavailable
from src.datasource.schemas import Table

log = logging.getLogger(__name__)


@dataclass
class Snapshot:
    """What the agents are shown about the database."""

    tables: list[Table] = field(default_factory=list)
    catalog_text: str = ""
    loaded_at: float = 0.0

    @property
    def ready(self) -> bool:
        return bool(self.tables and self.catalog_text)

    @property
    def table_count(self) -> int:
        return len(self.tables)

    def is_stale(self, ttl_s: int) -> bool:
        return self.ready and (time.monotonic() - self.loaded_at) > ttl_s


_lock = threading.Lock()
_snapshot = Snapshot()


def dsn() -> str:
    return service.build_dsn(
        host=datasource_settings.HOST,
        port=datasource_settings.PORT,
        dbname=datasource_settings.NAME,
        user=datasource_settings.USER,
        password=datasource_settings.PASSWORD,
    )


def _build() -> Snapshot:
    excluded = datasource_settings.excluded
    tables = [t for t in introspect.list_tables(dsn()) if t.name not in excluded]

    # An empty table can only ever produce an empty answer, so it is dropped
    # rather than described. This is re-checked on every refresh: a table that
    # fills up later comes back on its own.
    # Knowing which tables are empty is an improvement, not a requirement: if
    # the probe fails, describing a few tables that turn out to be empty is far
    # better than having no schema at all.
    if tables:
        try:
            populated = introspect.non_empty(dsn(), [t.name for t in tables])
        except Exception:  # noqa: BLE001 - never let an optimisation lose the schema
            log.warning("could not check which tables hold data; keeping all", exc_info=True)
        else:
            kept = [t for t in tables if t.name in populated]
            if kept:
                log.info("%d of %d tables hold data", len(kept), len(tables))
                tables = kept

    if not tables:
        raise DatabaseUnavailable(
            "Connected, but there are no readable tables. Check DB_NAME, the "
            "account's SELECT grants, and DB_EXCLUDE_TABLES."
        )
    # Fills in the comment of any table the database did not comment itself, so
    # the catalog carries words the question can actually match. A real
    # TABLE_COMMENT always wins.
    descriptions.apply(tables)
    return Snapshot(
        tables=tables,
        catalog_text=introspect.render_catalog(
            tables, max_columns=datasource_settings.CATALOG_MAX_COLUMNS
        ),
        loaded_at=time.monotonic(),
    )


def refresh() -> Snapshot:
    """Re-read the schema. Raises DatabaseUnavailable; keeps the old snapshot."""
    global _snapshot

    fresh = _build()  # built before the swap, so a failure changes nothing
    with _lock:
        _snapshot = fresh
    log.info("schema loaded: %d tables", fresh.table_count)
    return fresh


def current() -> Snapshot:
    """The snapshot to use for this request, re-reading it if it has aged out.

    Never raises: a refresh failure is logged and the previous snapshot is
    returned. An answer from a slightly old schema beats no answer.
    """
    with _lock:
        snapshot = _snapshot

    if snapshot.ready and not snapshot.is_stale(datasource_settings.SCHEMA_TTL_S):
        return snapshot

    try:
        return refresh()
    except DatabaseUnavailable as exc:
        if snapshot.ready:
            log.warning("schema refresh failed, using the previous one: %s", exc.message)
            return snapshot
        log.error("schema unavailable: %s", exc.message)
        return snapshot


def invalidate() -> None:
    """Force the next `current()` to re-read. Used after a stale-schema error."""
    with _lock:
        _snapshot.loaded_at = 0.0


def ready() -> bool:
    with _lock:
        return _snapshot.ready
