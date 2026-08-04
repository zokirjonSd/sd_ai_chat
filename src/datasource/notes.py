"""Operator notes about *this* database, handed to the agents that need them.

Every fix in this project is one of two kinds, and they are worth keeping apart:

*Structural* -- `ORDER BY ... DESC` is not an attack, an empty table cannot
answer anything, a conversation is two voices. These live in code and prompts,
apply to every database, and are the ones that make the app genuinely better.

*Local* -- "Pryamoy pradaja is a client, not a category", "orders join on
CLIENT_ID rather than ID". These are facts about one company's schema. No
amount of code can deduce them, because they are not in the schema: the model
only sees names and types, and a name that reads like a category is a category
as far as it can tell.

This module is where the local kind lives. It is a plain Markdown file a human
writes and edits, read fresh when it changes, and pasted into the router's and
the SQL agent's user turn. Nothing here is learned automatically -- claiming
otherwise would be a lie about what the app does. What it buys is that a fact
only has to be discovered once.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from src.datasource.config import datasource_settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_cache: tuple[float, str] | None = None  # (mtime, text)


def text() -> str:
    """The notes as written, or "" when there is no file.

    Re-read when the file changes on disk, so an operator correcting a note does
    not have to restart the server to see it take effect.
    """
    global _cache

    path = Path(datasource_settings.NOTES_PATH)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""

    with _lock:
        if _cache is not None and _cache[0] == mtime:
            return _cache[1]

    try:
        body = path.read_text(encoding="utf-8").strip()
    except OSError as exc:  # pragma: no cover - unreadable but present
        log.warning("could not read %s: %s", path, exc)
        return ""

    body = body[: datasource_settings.NOTES_MAX_CHARS]
    with _lock:
        _cache = (mtime, body)
    log.info("loaded %d characters of database notes from %s", len(body), path)
    return body


def block() -> str:
    """The notes wrapped for a prompt, or "" -- safe to concatenate either way."""
    body = text()
    return f"<database_notes>\n{body}\n</database_notes>\n\n" if body else ""


def invalidate() -> None:
    """Forget the cached copy. For tests, and for an explicit reload."""
    global _cache
    with _lock:
        _cache = None
