"""Read-only PostgreSQL execution.

Third layer of defence, after the firewall agent and sql_guard: the connection
itself is opened read-only with a statement timeout. Point DATABASE_URL at a
role that has SELECT and nothing else -- then a bug in either of the first two
layers still cannot write.
"""

from __future__ import annotations

from typing import Any

from config import settings


class DatabaseUnavailable(RuntimeError):
    pass


def _connect():
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - depends on install
        raise DatabaseUnavailable(
            "psycopg is not installed. Run: pip install -r requirements.txt"
        ) from exc

    if not settings.database_url:
        raise DatabaseUnavailable("DATABASE_URL is not set.")

    options = (
        f"-c default_transaction_read_only=on "
        f"-c statement_timeout={settings.statement_timeout_ms} "
        f"-c idle_in_transaction_session_timeout={settings.statement_timeout_ms}"
    )
    return psycopg.connect(settings.database_url, options=options), dict_row


def run_select(sql: str) -> list[dict[str, Any]]:
    """Execute a validated SELECT and return its rows as dicts."""
    conn, dict_row = _connect()
    with conn:
        conn.read_only = True
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql)
            return list(cur.fetchall())
