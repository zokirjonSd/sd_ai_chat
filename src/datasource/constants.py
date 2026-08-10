"""What generated SQL is allowed to contain, for MySQL and MariaDB."""

from __future__ import annotations

import re

NO_DATA_SENTINEL = "ERROR: Data not available in schema."

# `d0_order: buyurtmalar, savdo, sotuv` -- one line per table, as written by
# agents/schema_describer.py and stored by datasource/descriptions.py.
DESCRIPTION_LINE_RE = re.compile(
    r"^\s*(?P<table>[A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?P<words>[^\n]+?)\s*$", re.M
)

# How the SQL agent asks what a value actually looks like in the database,
# instead of guessing it: `LOOKUP: d0_client.NAME ~ pradaja`.
#
# It asks; it does not write the query. The SELECT is built in code from a
# routed table and column, with the search text reduced to a safe character set,
# so nothing the model produced is executed. See src/datasource/lookup.py.
LOOKUP_SENTINEL = "LOOKUP:"
LOOKUP_RE = re.compile(
    r"^\s*LOOKUP:\s*(?P<table>[A-Za-z_][A-Za-z0-9_]*)\s*\.\s*"
    r"(?P<column>[A-Za-z_][A-Za-z0-9_]*)\s*~\s*(?P<text>.+?)\s*$",
    re.M,
)

# Everything a search fragment may contain. A whitelist rather than an escape:
# a quote or a backslash is *removed*, so there is nothing left to escape wrong.
# Letters of any alphabet survive, which is the point -- the names being looked
# for are Uzbek and Russian.
LOOKUP_SAFE_CHARS = re.compile(r"[^\w\s.\-]", re.UNICODE)

# Anything that is not a read. `WITH` is allowed only when it resolves to a
# SELECT, which is checked separately (a CTE can hide `INSERT ... RETURNING`).
#
# `desc` is deliberately NOT here. It is MySQL's abbreviation for DESCRIBE, but
# only as the first word of a statement -- and a query has to start with SELECT
# or WITH to get this far, with anything after a `;` already rejected. Inside a
# query the only thing `DESC` can be is the sort direction, which every "who
# sold the most" and "what happened last" question needs. Blocking it did not
# stop an attack; it refused the ordinary questions this app exists to answer.
# `describe` stays: it has no in-query meaning, so it costs nothing to keep.
FORBIDDEN_KEYWORDS = frozenset(
    {
        "insert", "update", "delete", "drop", "alter", "truncate", "create",
        "grant", "revoke", "merge", "call", "do", "load", "handler", "replace",
        "rename", "analyze", "optimize", "repair", "check", "checksum", "flush",
        "lock", "unlock", "prepare", "execute", "deallocate", "declare",
        "fetch", "close", "begin", "start", "commit", "rollback", "savepoint",
        "release", "set", "reset", "explain", "describe", "show",
        "use", "kill", "install", "uninstall",
    }
)  # fmt: skip

# Catalogs and side channels. Agent 1 is told to block schema questions; these
# make it stick even when one is phrased as a business question.
FORBIDDEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\binformation_schema\b", re.I), "information_schema access"),
    (re.compile(r"\bperformance_schema\b", re.I), "performance_schema access"),
    (re.compile(r"\bmysql\s*\.", re.I), "mysql catalog access"),
    (re.compile(r"\bsys\s*\.", re.I), "sys schema access"),
    # Writes a file on the database server; the classic exfiltration route.
    (re.compile(r"\binto\s+(out|dump)file\b", re.I), "INTO OUTFILE/DUMPFILE"),
    (re.compile(r"\bload_file\s*\(", re.I), "LOAD_FILE()"),
    (re.compile(r"\b(sleep|benchmark)\s*\(", re.I), "SLEEP()/BENCHMARK()"),
    (re.compile(r"\bget_lock\s*\(", re.I), "GET_LOCK()"),
    # `INTO @var` and friends are not reads.
    (re.compile(r"\binto\s+(?!.*\bfrom\b)", re.I | re.S), "SELECT ... INTO"),
)

# MySQL error codes meaning "what you named is not there". On a live database
# these say the schema moved on since it was read, not that the query was wrong.
STALE_SCHEMA_ERRNOS = {
    1146,  # ER_NO_SUCH_TABLE
    1054,  # ER_BAD_FIELD_ERROR
    1109,  # ER_UNKNOWN_TABLE
    1049,  # ER_BAD_DB_ERROR
}
