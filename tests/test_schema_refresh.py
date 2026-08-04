"""The schema snapshot must survive the database changing underneath it.

In production the database is live: migrations land, tables appear, columns get
renamed. The app holds one snapshot for everyone, so without these paths a
running server quietly starts writing queries against columns that no longer
exist.

The prompt cache is not the problem here — it keys on the prompt text, so a
changed catalog simply misses once and re-caches. The snapshot is the problem.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.chat import service as chat_service
from src.datasource import introspect, schema_cache
from src.datasource.exceptions import DatabaseUnavailable, SchemaOutOfDate
from src.datasource.schemas import Column, Table
from tests.conftest import FAKE_TABLES

NEW_TABLE = Table(
    schema="testdb",
    name="invoices",
    columns=[Column("id", "bigint", False), Column("total", "decimal(12,2)", False)],
    primary_key=["id"],
)


class TestStaleness:
    def test_a_fresh_snapshot_is_not_stale(self, fake_db: None):
        assert not schema_cache.current().is_stale(ttl_s=600)

    def test_a_snapshot_goes_stale(self, fake_db: None):
        assert schema_cache.current().is_stale(ttl_s=0)

    def test_an_empty_snapshot_is_never_stale(self):
        assert not schema_cache.Snapshot().is_stale(ttl_s=0)


class TestRefresh:
    def test_picks_up_a_new_table(self, fake_db: None, monkeypatch):
        assert "invoices" not in [t.name for t in schema_cache.current().tables]

        monkeypatch.setattr(introspect, "list_tables", lambda dsn: [*FAKE_TABLES, NEW_TABLE])
        snapshot = schema_cache.refresh()

        assert "invoices" in [t.name for t in snapshot.tables]
        assert "invoices(id, total)" in snapshot.catalog_text

    def test_drops_a_table_that_disappeared(self, fake_db: None, monkeypatch):
        monkeypatch.setattr(introspect, "list_tables", lambda dsn: FAKE_TABLES[:1])
        assert [t.name for t in schema_cache.refresh().tables] == ["customers"]

    def test_honours_the_operator_exclusion_list(self, fake_db: None, monkeypatch):
        """A table named in DB_EXCLUDE_TABLES must never reach a model."""
        from src.datasource.config import datasource_settings

        monkeypatch.setattr(datasource_settings, "EXCLUDE_TABLES", "orders")
        snapshot = schema_cache.refresh()
        assert "orders" not in [t.name for t in snapshot.tables]
        assert "orders" not in snapshot.catalog_text

    def test_a_failed_refresh_leaves_the_old_snapshot_alone(self, fake_db: None, monkeypatch):
        """A database blip must not leave the chat with no schema."""
        before = [t.name for t in schema_cache.current().tables]

        def boom(dsn):
            raise DatabaseUnavailable("connection refused")

        monkeypatch.setattr(introspect, "list_tables", boom)
        schema_cache.invalidate()

        # current() swallows the failure and returns what it had.
        assert [t.name for t in schema_cache.current().tables] == before

    def test_a_refresh_returning_nothing_is_a_failure_not_an_empty_schema(
        self, fake_db: None, monkeypatch
    ):
        monkeypatch.setattr(introspect, "list_tables", lambda dsn: [])
        with pytest.raises(DatabaseUnavailable):
            schema_cache.refresh()
        # The good snapshot is still in place.
        assert schema_cache.current().ready


class TestStaleQueryRecovery:
    def test_an_undefined_column_invalidates_the_snapshot_and_says_so(
        self, ready_client: TestClient, monkeypatch
    ):
        def stale(sql):
            raise SchemaOutOfDate("Unknown column 'total' in 'field list'")

        monkeypatch.setattr(chat_service, "_execute", stale)
        body = ready_client.post("/api/chat", data={"message": "Show me every customer"}).json()

        assert body["stage"] == "execute"
        assert "changed" in body["answer"]
        # The database's own wording names columns -- it must not leak.
        assert "Unknown column" not in body["answer"]
        assert schema_cache.current().is_stale(ttl_s=10**6) is False  # it re-read

    @pytest.mark.parametrize("errno", [1146, 1054, 1109, 1049])
    def test_errnos_that_mean_the_snapshot_moved(self, errno: int):
        from src.datasource.constants import STALE_SCHEMA_ERRNOS

        assert errno in STALE_SCHEMA_ERRNOS

    def test_an_ordinary_error_is_not_treated_as_staleness(self):
        from src.datasource.constants import STALE_SCHEMA_ERRNOS

        assert 1064 not in STALE_SCHEMA_ERRNOS  # ER_PARSE_ERROR
        assert 3024 not in STALE_SCHEMA_ERRNOS  # ER_QUERY_TIMEOUT
