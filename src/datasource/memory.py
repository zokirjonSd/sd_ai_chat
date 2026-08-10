"""SQL that already answered a question, kept for when it is asked again.

People ask the same twenty questions. Measured on this database, a data question
costs about 5.2 seconds and **98% of it is waiting for a model** -- the database
itself answers in 60ms. Two of those four calls decide *which tables* and *what
SQL*, and for a question that has been asked before, both were decided already.

So an exact repeat runs the stored query and skips them: 4 model calls become 2.

**Exact, not similar.** The match is on the guard's `clean_query` -- already
resolved and standalone, so "va o'tgan oy-chi?" arrives here as a full question
and different phrasings of the same intent converge. Normalisation goes no
further than case, whitespace and trailing punctuation. "Sales last month" and
"sales this month" differ by one word and mean different things; anything fuzzier
answers a question nobody asked, confidently. Similar questions are already
served by `examples.py`, which shows them to the SQL agent rather than trusting
them.

**Remembering is not the same as being right.** What is stored is a query that
ran and returned rows -- not one anybody confirmed. The reason that is safe
enough here is narrow: for an identical question the model would almost
certainly write the same SQL again, so reuse does not add a wrong answer that
was not already there. It does freeze one, which is why the file is plain text
a person can edit or delete.

Stale entries cost nothing: the stored SQL goes through `sql_guard.validate()`
again before it runs, and a failure drops the entry and falls back to the full
pipeline.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from src.datasource.config import datasource_settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_cache: tuple[float, dict[str, Remembered]] | None = None  # (mtime, {key: entry})

_PUNCTUATION = re.compile(r"[^\w\s]+", re.UNICODE)


@dataclass(frozen=True)
class Remembered:
    question: str
    sql: str
    tables: list[str]


def key(question: str) -> str:
    """The form two askings of the same question have in common.

    Case, spacing and the question mark. Nothing that changes meaning: a rule
    that folded "o'tgan" into "shu" would answer about the wrong month.
    """
    return " ".join(_PUNCTUATION.sub(" ", (question or "").lower()).split())


def _path() -> Path:
    return Path(datasource_settings.MEMORY_PATH)


def _load() -> dict[str, Remembered]:
    global _cache

    path = _path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}

    with _lock:
        if _cache is not None and _cache[0] == mtime:
            return _cache[1]

    found: dict[str, Remembered] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue  # a half-written line is not a reason to lose the rest
            question, sql = row.get("question", ""), row.get("sql", "")
            if question and sql:
                found[key(question)] = Remembered(
                    question=question, sql=sql, tables=list(row.get("tables") or [])
                )
    except OSError as exc:  # pragma: no cover - present but unreadable
        log.warning("could not read %s: %s", path, exc)
        return {}

    with _lock:
        _cache = (mtime, found)
    return found


def recall(question: str) -> Remembered | None:
    """The query that answered this exact question before, or None."""
    if not datasource_settings.MEMORY_MAX:
        return None
    return _load().get(key(question))


def remember(question: str, sql: str, tables: list[str]) -> None:
    """Keep a query that ran and returned rows. Never raises.

    Rewrites the whole file rather than appending: an entry for a question
    already known has to replace it, not sit behind it, and the file is a few
    hundred short lines.
    """
    limit = datasource_settings.MEMORY_MAX
    if not limit or not question.strip() or not sql.strip():
        return

    entries = dict(_load())
    entries[key(question)] = Remembered(question=question, sql=sql, tables=list(tables))
    # Oldest first, so trimming drops what has not been asked for longest.
    trimmed = list(entries.values())[-limit:]

    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "".join(
                json.dumps(
                    {"question": e.question, "sql": e.sql, "tables": e.tables},
                    ensure_ascii=False,
                )
                + "\n"
                for e in trimmed
            ),
            encoding="utf-8",
        )
    except OSError as exc:  # pragma: no cover - unwritable directory
        log.warning("could not write %s: %s", path, exc)
        return
    invalidate()


def forget(question: str) -> None:
    """Drop one entry, after its query failed to run. Never raises."""
    entries = dict(_load())
    if entries.pop(key(question), None) is None:
        return
    log.info("forgetting a remembered query that no longer runs: %r", question)
    try:
        _path().write_text(
            "".join(
                json.dumps(
                    {"question": e.question, "sql": e.sql, "tables": e.tables},
                    ensure_ascii=False,
                )
                + "\n"
                for e in entries.values()
            ),
            encoding="utf-8",
        )
    except OSError:  # pragma: no cover - unwritable
        return
    invalidate()


def invalidate() -> None:
    """Forget the cached copy. For tests, and after a write."""
    global _cache
    with _lock:
        _cache = None
