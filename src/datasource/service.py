"""Read-only access to the user's MySQL or MariaDB database.

Second layer of defence, after `sql_guard`: every connection is put into
read-only mode before anything the model produced can run. The credentials come
from the user at setup time, so the app cannot control what their account is
allowed to do -- which is why `probe_write_access` exists and why the setup page
tells them to point this at an account holding SELECT and nothing else.
"""

from __future__ import annotations

import contextlib
from typing import Any
from urllib.parse import quote, unquote, urlparse

from src.datasource.config import datasource_settings
from src.datasource.constants import STALE_SCHEMA_ERRNOS
from src.datasource.exceptions import DatabaseUnavailable, QueryFailed, SchemaOutOfDate

DEFAULT_PORT = 3306


def build_dsn(*, host: str, port: int, dbname: str, user: str, password: str) -> str:
    return (
        f"mysql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{quote(host, safe='')}:{port}/{quote(dbname, safe='')}"
    )


def parse_dsn(dsn: str) -> dict:
    parsed = urlparse(dsn)
    return {
        "host": unquote(parsed.hostname or "localhost"),
        "port": parsed.port or DEFAULT_PORT,
        "user": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
        "database": unquote((parsed.path or "/").lstrip("/")),
    }


def database_name(dsn: str) -> str:
    return parse_dsn(dsn)["database"]


def redact(dsn: str) -> str:
    """A DSN safe to show or log -- password replaced."""
    if "://" not in dsn or "@" not in dsn:
        return dsn
    scheme, rest = dsn.split("://", 1)
    creds, tail = rest.rsplit("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:***@{tail}"


def _driver():
    try:
        import pymysql
    except ImportError as exc:  # pragma: no cover - depends on install
        raise DatabaseUnavailable(
            "pymysql is not installed. Run: pip install -e '.[dev,all]'"
        ) from exc
    return pymysql


def connect(dsn: str):
    """Open a read-only, time-limited connection."""
    pymysql = _driver()
    if not dsn:
        raise DatabaseUnavailable("No database is connected.")

    try:
        conn = pymysql.connect(
            **parse_dsn(dsn),
            cursorclass=pymysql.cursors.DictCursor,
            charset="utf8mb4",
            connect_timeout=datasource_settings.CONNECT_TIMEOUT_S,
            read_timeout=datasource_settings.STATEMENT_TIMEOUT_MS // 1000 + 5,
            autocommit=True,
        )
    except pymysql.Error as exc:
        raise DatabaseUnavailable(str(exc).strip().splitlines()[0]) from exc

    # MySQL has no read-only connection *option*, so it is set as a statement
    # right after connecting -- before anything the model produced can run.
    with conn.cursor() as cur:
        cur.execute("SET SESSION TRANSACTION READ ONLY")
        try:
            cur.execute(
                "SET SESSION MAX_EXECUTION_TIME=%s",
                (datasource_settings.STATEMENT_TIMEOUT_MS,),
            )
        except pymysql.Error:
            # MariaDB spells it differently, and older MySQL lacks it entirely.
            # The driver read timeout is the backstop either way.
            with contextlib.suppress(pymysql.Error):
                cur.execute(
                    "SET SESSION max_statement_time=%s",
                    (datasource_settings.STATEMENT_TIMEOUT_MS / 1000,),
                )
    return conn


def run_select(dsn: str, sql: str) -> list[dict[str, Any]]:
    """Execute an already-validated SELECT and return its rows as dicts.

    Raises `SchemaOutOfDate` when the database says a named table or column does
    not exist -- the caller re-reads the schema and tries again, which is what
    keeps a long session usable across a deploy.

    Every other rejection becomes `QueryFailed`, carrying the database's own
    words. Those are the SQL a model gets wrong -- `ONLY_FULL_GROUP_BY`, an
    ambiguous column after a join, a function this server does not have -- and
    they used to travel up as a raw driver error, past `ask()`, and out as a 500
    with nothing written to the journal.
    """
    pymysql = _driver()
    conn = connect(dsn)
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(sql)
            except pymysql.Error as exc:
                if exc.args and exc.args[0] in STALE_SCHEMA_ERRNOS:
                    raise SchemaOutOfDate(str(exc.args[-1])[:200]) from exc
                raise QueryFailed(str(exc.args[-1] if exc.args else exc)[:300]) from exc
            return list(cur.fetchall())
    finally:
        conn.close()


_WRITE_PROBE_SQL = """
    SELECT COUNT(*) AS n
    FROM information_schema.SCHEMA_PRIVILEGES
    WHERE GRANTEE LIKE CONCAT("'", SUBSTRING_INDEX(CURRENT_USER(), '@', 1), "'@%%")
      AND PRIVILEGE_TYPE IN ('INSERT', 'UPDATE', 'DELETE')
      AND TABLE_SCHEMA = %s
"""


def probe_write_access(dsn: str) -> bool:
    """Does the connecting account hold write privileges?

    Answering yes does not mean this app will write -- the connection is
    read-only and `sql_guard` rejects writes outright. It means the credentials
    are broader than the job needs, which is worth telling the user about while
    they can still swap them.
    """
    conn = connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(_WRITE_PROBE_SQL, (database_name(dsn),))
            row = cur.fetchone()
            if row and row["n"]:
                return True
            # SCHEMA_PRIVILEGES misses table-level grants and says nothing
            # useful for root, so ask the server directly.
            cur.execute("SHOW GRANTS FOR CURRENT_USER()")
            grants = " ".join(str(v) for r in cur.fetchall() for v in r.values()).upper()
            return "ALL PRIVILEGES" in grants or "INSERT" in grants
    except Exception:  # noqa: BLE001 - a warning probe must never block setup
        return False
    finally:
        conn.close()


def count_rows(dsn: str, sql: str) -> int | None:
    """Total rows a query would return. None when it cannot be counted cheaply.

    Failure is not an error worth surfacing: the count exists to say "200 of
    5,213" instead of "200", and a missing number just means the sentence is
    less informative.
    """
    try:
        rows = run_select(dsn, sql)
    except Exception:  # noqa: BLE001 - an informational count must never break a turn
        return None
    if not rows:
        return None
    value = next(iter(rows[0].values()))
    return int(value) if value is not None else None
