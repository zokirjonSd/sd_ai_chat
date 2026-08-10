"""A line of plain words for each table, in the language questions are asked in.

The schema is English -- `d0_order`, `d0_client` -- and the questions are Uzbek.
Measured on nine real tables and six real questions, picking the right table
scored **0 of 6** on word overlap, because "savdo" and `d0_order` share nothing;
not one character, and not enough meaning for a small multilingual model either.
The same six scored **6 of 6** once each table carried a line saying what it
holds.

`TABLE_COMMENT` is where that line belongs, and `introspect.py` reads it. But
writing comments onto a live production database is a big ask for an app that
otherwise only ever reads. So this is the same information kept **beside** the
database instead of inside it:

    d0_order: buyurtmalar, savdo, sotuv, zakaz

Written once by `agents/schema_describer.py` and cached to disk against a hash
of the catalog, so it is regenerated when the schema actually changes rather
than on a timer. A real `TABLE_COMMENT` always wins -- a human who wrote one
meant it, and a generated guess must never overwrite it.

The file is plain text on purpose. A generated description that is wrong is
corrected by editing the line, which is the same contract as `notes.md`.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from pathlib import Path

from src.datasource.config import datasource_settings
from src.datasource.schemas import Table

log = logging.getLogger(__name__)

_lock = threading.Lock()
_cache: tuple[float, dict[str, str]] | None = None  # (mtime, {table: words})

_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+?)\s*$", re.M)
_HASH_RE = re.compile(r"^\s*#\s*schema:\s*([0-9a-f]{8,})\s*$", re.M)
_HEADER = "# Generated table descriptions -- edit freely; a corrected line is kept.\n"


def schema_hash(tables: list[Table]) -> str:
    """Identifies the schema this file was written for.

    Names only. A description says what a table *is*, which does not change when
    a column is added -- so regenerating on every column change would spend a
    model call to rewrite the same words.
    """
    joined = "\n".join(sorted(t.name for t in tables))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _path() -> Path:
    return Path(datasource_settings.DESCRIPTIONS_PATH)


def load() -> dict[str, str]:
    """Every description on disk, re-read when the file changes."""
    global _cache

    path = _path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}

    with _lock:
        if _cache is not None and _cache[0] == mtime:
            return _cache[1]

    try:
        body = path.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - present but unreadable
        log.warning("could not read %s: %s", path, exc)
        return {}

    found = {m.group(1).lower(): m.group(2) for m in _LINE_RE.finditer(body)}
    with _lock:
        _cache = (mtime, found)
    return found


def stored_hash() -> str:
    try:
        found = _HASH_RE.search(_path().read_text(encoding="utf-8"))
    except OSError:
        return ""
    return found.group(1) if found else ""


def is_current(tables: list[Table]) -> bool:
    """Whether the file on disk was written for this set of tables."""
    return bool(tables) and stored_hash() == schema_hash(tables)


def apply(tables: list[Table]) -> None:
    """Fill in the comment of every table that has none, in place.

    A `TABLE_COMMENT` from the database is left alone. Someone wrote it against
    the real data; a description inferred from a name is a weaker source and
    must not overwrite a stronger one.
    """
    described = load()
    if not described:
        return
    filled = 0
    for table in tables:
        if table.comment:
            continue
        words = described.get(table.name.lower())
        if words:
            table.comment = words
            filled += 1
    if filled:
        log.info("described %d table(s) from %s", filled, _path())


def save(descriptions: dict[str, str], tables: list[Table]) -> None:
    """Write the file, stamped with the schema it was written for.

    Lines already on disk win: regenerating must not silently discard a
    correction somebody made by hand.
    """
    existing = load()
    merged = {**descriptions, **existing}
    lines = [_HEADER, f"# schema: {schema_hash(tables)}\n", "\n"]
    lines += [f"{name}: {merged[name]}\n" for name in sorted(merged)]

    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(lines), encoding="utf-8")
    except OSError as exc:  # pragma: no cover - unwritable directory
        log.warning("could not write %s: %s", path, exc)
        return
    invalidate()
    log.info("wrote %d table description(s) to %s", len(merged), path)


def invalidate() -> None:
    """Forget the cached copy. For tests, and after a write."""
    global _cache
    with _lock:
        _cache = None
