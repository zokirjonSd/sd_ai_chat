"""Deterministic SQL validator.

The firewall agent is a filter, not a security boundary -- a model can be talked
out of its instructions. This module is the boundary: it runs on the generated
SQL after the model is done, with no model in the loop, and it is what actually
prevents a write from reaching the database. The read-only connection is the
second layer, and the user's own database role is the third.

All checks run against a *mask* of the query: a same-length copy in which string
literals and comments are blanked out. Because the mask preserves length, an
offset found in it points at the same character in the original, so checks can
be strict about keywords without corrupting the SQL that actually executes.

Getting the masking wrong is not a cosmetic bug. MySQL treats `\\` as an escape
inside every string literal and accepts `#` as a line comment; read a literal's
end wrong and a `;` inside data starts looking like a second statement -- or
worse, a real second statement stops looking like one.
"""

from __future__ import annotations

import re

from src.datasource.constants import (
    FORBIDDEN_KEYWORDS,
    FORBIDDEN_PATTERNS,
    NO_DATA_SENTINEL,
)
from src.datasource.exceptions import UnsafeSQLError
from src.datasource.schemas import SafeQuery

__all__ = [
    "NO_DATA_SENTINEL",
    "SafeQuery",
    "UnsafeSQLError",
    "count_query",
    "mask",
    "page",
    "strip_fences",
    "validate",
]

_LIMIT_RE = re.compile(r"\blimit\s+(\d+)", re.I)
_FENCE_RE = re.compile(r"^\s*```(?:sql)?\s*|\s*```\s*$", re.I)
_WORD_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_CTE_SELECT_RE = re.compile(r"\)\s*select\b", re.I)


def strip_fences(raw: str) -> str:
    """Models occasionally wrap SQL in markdown despite being told not to."""
    return _FENCE_RE.sub("", raw.strip()).strip()


# MySQL lexical rules.
_QUOTE = "`"  # identifier quote
_BACKSLASH_ESCAPES = True  # `\` escapes inside every string, not just E'...'


def mask(sql: str) -> str:
    """Blank out string literals and comments, preserving length and offsets.

    Backtick-quoted identifiers are left *visible* on purpose: quoting a name
    must not be a way to smuggle `` `mysql`.user `` past the pattern checks. The
    cost is that a column genuinely named `drop` is rejected, which is the safe
    error.
    """
    quote = _QUOTE

    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]

        if ch in ("'", '"') and ch != quote:
            out.append(" ")
            i += 1
            escapes = _BACKSLASH_ESCAPES
            while i < n:
                if escapes and sql[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if sql[i] == ch:
                    if i + 1 < n and sql[i + 1] == ch:  # doubled quote, stays inside
                        out.append("  ")
                        i += 2
                        continue
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if sql[i] == "\n" else " ")
                i += 1
            continue

        if ch == quote:  # quoted identifier: copy through
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == quote:
                    i += 1
                    break
                i += 1
            continue

        if (ch == "-" and sql.startswith("--", i)) or ch == "#":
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

        out.append(ch)
        i += 1

    masked = "".join(out)
    if len(masked) != len(sql):  # pragma: no cover - guards the core invariant
        raise UnsafeSQLError("mask did not preserve offsets")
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

    # Quote characters are replaced by spaces (not removed -- offsets still have
    # to line up) before the pattern checks. Without this, `` `mysql`.`user` ``
    # slips past a `\bmysql\s*\.` rule that catches `mysql.user`: the closing
    # backtick sits between the name and the dot. Quoting a catalog name must not
    # be a way around the rule that forbids it.
    quoted_out = masked.replace(_QUOTE, " ")
    for pattern, label in FORBIDDEN_PATTERNS:
        if pattern.search(quoted_out):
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


def _limit_span(sql: str) -> tuple[int, int] | None:
    """Where the LIMIT clause sits, found on the mask so literals cannot fool it."""
    found = _LIMIT_RE.search(mask(sql))
    return found.span() if found else None


def page(query: SafeQuery, limit: int, offset: int) -> str:
    """Re-page an already-validated query.

    The SQL is not regenerated: this rewrites the LIMIT of a string that has
    already been through `validate()`, and the numbers are integers this code
    supplies. Nothing the model wrote is re-parsed, so paging cannot become a
    way to smuggle a second statement in behind a page number.
    """
    limit, offset = max(1, int(limit)), max(0, int(offset))
    clause = f"LIMIT {limit} OFFSET {offset}"

    span = _limit_span(query.sql)
    if span is None:  # validate() always adds one, so this is belt and braces
        return f"{query.sql.rstrip()}\n{clause}"
    start, end = span
    return f"{query.sql[:start]}{clause}{query.sql[end:]}".rstrip()


def count_query(query: SafeQuery) -> str:
    """A query counting every row the original would return, ignoring its LIMIT.

    Wrapping rather than rewriting is what makes this correct for the queries
    that actually get truncated -- GROUP BY, DISTINCT, HAVING. Counting the base
    table instead would report a number that has nothing to do with the answer.
    """
    span = _limit_span(query.sql)
    inner = query.sql[: span[0]].rstrip() if span else query.sql.rstrip()
    inner = inner.rstrip(";").rstrip()
    return f"SELECT COUNT(*) AS total FROM (\n{inner}\n) AS _counted"
