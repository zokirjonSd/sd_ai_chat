"""Deterministic SQL validator.

The firewall agent is a filter, not a security boundary -- a model can be talked
out of its instructions. This module is the boundary: it runs on the generated
SQL after the model is done, with no model in the loop, and it is what actually
prevents a write from reaching the database. The read-only DB role in db.py is
the second layer.

All checks run against a *mask* of the query: a same-length copy in which string
literals and comments are blanked out. Because the mask preserves length, an
offset found in it points at the same character in the original, so checks can
be strict about keywords without corrupting the SQL that actually executes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NO_DATA_SENTINEL = "ERROR: Data not available in schema."

# Anything that is not a read. `WITH` is allowed only when it resolves to a
# SELECT, which is checked separately (a CTE can hide `INSERT ... RETURNING`).
FORBIDDEN_KEYWORDS = frozenset(
    {
        "insert", "update", "delete", "drop", "alter", "truncate", "create",
        "grant", "revoke", "merge", "call", "do", "copy", "vacuum", "analyze",
        "reindex", "refresh", "cluster", "lock", "listen", "notify", "unlisten",
        "prepare", "execute", "deallocate", "declare", "fetch", "move", "close",
        "begin", "start", "commit", "rollback", "savepoint", "release",
        "set", "reset", "discard", "explain", "comment", "import",
    }
)

# Introspection and side-channel surfaces. Agent 1 is told to block schema
# questions; this makes it stick even when one is phrased as a business question.
FORBIDDEN_PATTERNS = (
    (re.compile(r"\binformation_schema\b", re.I), "information_schema access"),
    (re.compile(r"\bpg_[a-z_]+\b", re.I), "pg_* catalog access"),
    (re.compile(r"\bcurrent_setting\s*\(", re.I), "current_setting()"),
    (re.compile(r"\bset_config\s*\(", re.I), "set_config()"),
    (re.compile(r"\bdblink\b", re.I), "dblink()"),
    (re.compile(r"\blo_(import|export)\b", re.I), "large object I/O"),
    (re.compile(r"\binto\s+(?!.*\bfrom\b)", re.I | re.S), "SELECT ... INTO"),
)

_LIMIT_RE = re.compile(r"\blimit\s+(\d+)", re.I)
_FENCE_RE = re.compile(r"^\s*```(?:sql)?\s*|\s*```\s*$", re.I)
_WORD_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_CTE_SELECT_RE = re.compile(r"\)\s*select\b", re.I)
_DOLLAR_OPEN_RE = re.compile(r"\$\w*\$")


class UnsafeSQLError(ValueError):
    """Raised when generated SQL fails validation. Never surface the reason to the user."""


@dataclass(frozen=True)
class SafeQuery:
    sql: str
    truncated_to: int


def strip_fences(raw: str) -> str:
    """Models occasionally wrap SQL in markdown despite being told not to."""
    return _FENCE_RE.sub("", raw.strip()).strip()


def mask(sql: str) -> str:
    """Blank out string literals and comments, preserving length and offsets.

    Double-quoted identifiers are left visible on purpose: quoting a name must
    not be a way to smuggle `"pg_tables"` past the pattern checks. The cost is
    that a column genuinely named "drop" is rejected, which is the safe error.
    """
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]

        if ch == "'":
            escapes = i > 0 and sql[i - 1] in "Ee"
            out.append(" ")
            i += 1
            while i < n:
                if escapes and sql[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":  # doubled quote, stays inside
                        out.append("  ")
                        i += 2
                        continue
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if sql[i] == "\n" else " ")
                i += 1
            continue

        if ch == '"':  # quoted identifier: copy through, but don't mistake ' for a string
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == '"':
                    i += 1
                    break
                i += 1
            continue

        if ch == "-" and sql.startswith("--", i):
            while i < n and sql[i] != "\n":
                out.append(" ")
                i += 1
            continue

        if ch == "/" and sql.startswith("/*", i):
            depth = 0
            while i < n:
                if sql.startswith("/*", i):
                    depth += 1
                    out.append("  ")
                    i += 2
                    continue
                if sql.startswith("*/", i):
                    depth -= 1
                    out.append("  ")
                    i += 2
                    if depth == 0:
                        break
                    continue
                out.append("\n" if sql[i] == "\n" else " ")
                i += 1
            continue

        if ch == "$":
            opener = _DOLLAR_OPEN_RE.match(sql, i)
            if opener:
                tag = opener.group(0)
                end = sql.find(tag, opener.end())
                stop = (end + len(tag)) if end != -1 else n
                out.append("".join("\n" if c == "\n" else " " for c in sql[i:stop]))
                i = stop
                continue

        out.append(ch)
        i += 1

    masked = "".join(out)
    assert len(masked) == len(sql), "mask must preserve offsets"
    return masked


def validate(raw_sql: str, max_rows: int) -> SafeQuery:
    """Return a query that is safe to execute, or raise UnsafeSQLError."""
    sql = strip_fences(raw_sql)
    if not sql:
        raise UnsafeSQLError("empty query")
    if sql.startswith(NO_DATA_SENTINEL):
        raise UnsafeSQLError("model reported the schema cannot answer this")

    masked = mask(sql)

    # One statement only. A trailing semicolon is fine; anything after it is not.
    semicolon = masked.find(";")
    if semicolon != -1:
        if masked[semicolon + 1 :].strip():
            raise UnsafeSQLError("multiple statements")
        sql, masked = sql[:semicolon], masked[:semicolon]

    if not re.match(r"^\s*(select|with)\b", masked, re.I):
        raise UnsafeSQLError("query does not start with SELECT or WITH")

    hit = {w.lower() for w in _WORD_RE.findall(masked)} & FORBIDDEN_KEYWORDS
    if hit:
        raise UnsafeSQLError(f"forbidden keyword(s): {', '.join(sorted(hit))}")

    for pattern, label in FORBIDDEN_PATTERNS:
        if pattern.search(masked):
            raise UnsafeSQLError(f"forbidden construct: {label}")

    # A WITH chain must still terminate in a SELECT at the top level.
    if masked.lstrip().lower().startswith("with") and not _CTE_SELECT_RE.search(masked):
        raise UnsafeSQLError("CTE does not resolve to a SELECT")

    # Enforce a row cap. Offsets come from the mask, edits apply to the original.
    executable = sql.rstrip()
    truncated_to = max_rows
    limit = _LIMIT_RE.search(masked)
    if limit:
        requested = int(limit.group(1))
        if requested > max_rows:
            start, end = limit.span()
            executable = f"{sql[:start]}LIMIT {max_rows}{sql[end:]}".rstrip()
        else:
            truncated_to = requested
    else:
        executable = f"{executable}\nLIMIT {max_rows}"

    return SafeQuery(sql=executable.strip(), truncated_to=truncated_to)
