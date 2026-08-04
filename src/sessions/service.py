"""In-memory session store.

Nothing is written to disk. A restart clears every session, which is the
intended trade: the store holds a user's API key and their database password,
and neither has a good reason to outlive the process.

The session id is a 256-bit random token in an httponly cookie. It is not
signed, and does not need to be: an attacker who cannot guess the token gains
nothing by forging one, because an unknown token simply mints a fresh empty
session.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field

from src.sessions.config import session_settings
from src.sessions.models import ChatContext


@dataclass
class Entry:
    ctx: ChatContext = field(default_factory=ChatContext)
    created_at: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)


class SessionStore:
    def __init__(self, ttl_s: int | None = None) -> None:
        self._ttl = ttl_s if ttl_s is not None else session_settings.TTL_S
        self._lock = threading.Lock()
        self._items: dict[str, Entry] = {}

    def _evict_locked(self, now: float) -> None:
        stale = [k for k, e in self._items.items() if now - e.last_seen > self._ttl]
        for key in stale:
            del self._items[key]

    def load(self, session_id: str | None) -> tuple[str, Entry]:
        """Return the session for this id, creating one when missing or expired."""
        now = time.monotonic()
        with self._lock:
            self._evict_locked(now)
            entry = self._items.get(session_id) if session_id else None
            if entry is None:
                session_id = secrets.token_urlsafe(32)
                entry = Entry()
                self._items[session_id] = entry
            entry.last_seen = now
            return session_id, entry

    def drop(self, session_id: str | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._items.pop(session_id, None)

    def count(self) -> int:
        with self._lock:
            self._evict_locked(time.monotonic())
            return len(self._items)


store = SessionStore()
