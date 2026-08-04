"""Per-conversation state.

A session holds the AI the user chose and what they have asked so far -- nothing
else. The database is server configuration and its schema is shared by everyone
(`datasource/schema_cache.py`), so neither belongs here.

What is per-session is the API key, and that is exactly what must not leak
between users.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.agents.config import agents_settings


@dataclass(frozen=True)
class Turn:
    """One completed exchange. Only what is safe to feed back into a later turn.

    Note what is absent: the raw user text and the result rows. Neither is ever
    replayed to a later agent -- that is what keeps a prompt injection from
    surviving past the turn it arrived on.
    """

    question: str  # the guard's cleaned question, never the raw input
    sql: str | None
    row_count: int
    # What the assistant said back. Needed because a conversation is a pair of
    # voices: when the reply was "shall I show you the top months instead?", a
    # bare "yes" means nothing without it, and the assistant answers its own
    # offer with "sure, what would you like to know?" -- which is absurd.
    answer: str = ""
    # Which tables produced this answer. A follow-up on the same subject has to
    # be routed to the same place, or the app contradicts itself: "you have 9
    # bonus packages" followed by "you have none" is two tables, not two facts.
    tables: list[str] = field(default_factory=list)


def _fit(items: list[str], budget: int) -> list[str]:
    """The longest suffix of `items` fitting inside `budget` characters."""
    kept: list[str] = []
    used = 0
    for item in reversed(items):
        used += len(item) + 1
        if used > budget and kept:
            break
        kept.append(item)
    kept.reverse()
    return kept


@dataclass(frozen=True)
class Page:
    """The last result a question produced, so "show me more" can continue it.

    Storing the query rather than the rows is what makes the next page cost one
    model call instead of three: nothing is re-routed and no SQL is rewritten.
    """

    question: str
    sql: str
    offset: int
    page_size: int
    total: int | None

    @property
    def shown(self) -> int:
        return self.offset + self.page_size

    @property
    def has_more(self) -> bool:
        return self.total is not None and self.shown < self.total


@dataclass
class ChatContext:
    """One user's session: which AI, and what they have asked so far."""

    provider_id: str = ""
    api_key: str = ""
    model: str = ""
    turns: list[Turn] = field(default_factory=list)
    last_page: Page | None = None

    @property
    def ai_ready(self) -> bool:
        return bool(self.provider_id and self.api_key and self.model)

    @property
    def ready(self) -> bool:
        """The database is server configuration, so choosing an AI is all a
        session has to do before it can chat."""
        return self.ai_ready

    def record(self, turn: Turn) -> None:
        """Remember a completed turn.

        The whole conversation is kept. Only a runaway session is trimmed, and
        only at a bound far above any real chat.
        """
        self.turns.append(turn)
        if len(self.turns) > agents_settings.MAX_TURNS:
            del self.turns[: -agents_settings.MAX_TURNS]

    def recent_questions(self) -> list[str]:
        """Prior questions, oldest first, as many as the budget allows.

        Trimmed from the front: a reference like "and last month?" points at the
        most recent turn, so the newest are the ones that must survive.
        """
        return _fit([t.question for t in self.turns], agents_settings.HISTORY_CHARS)

    def last_tables(self) -> list[str]:
        """Tables the most recent data question was answered from."""
        for turn in reversed(self.turns):
            if turn.tables:
                return turn.tables
        return []

    def recent_exchanges(self) -> list[tuple[str, str]]:
        """Prior turns as (question, reply), oldest first, within the budget.

        The reply is trimmed: what matters is what was offered or stated, and
        a full table of results would swallow the budget in one turn.
        """
        turns = [(t.question, t.answer[: agents_settings.ANSWER_RECALL_CHARS]) for t in self.turns]
        kept = _fit([q + a for q, a in turns], agents_settings.HISTORY_CHARS)
        return turns[len(turns) - len(kept) :] if kept else []

    def recent_pairs(self) -> list[tuple[str, str]]:
        pairs = [(t.question, t.sql) for t in self.turns if t.sql]
        kept = _fit([f"{q}{sql}" for q, sql in pairs], agents_settings.SQL_HISTORY_CHARS)
        return pairs[len(pairs) - len(kept) :] if kept else []

    def redacted(self) -> dict[str, object]:
        """Safe to log or render. Never includes the key or the password."""
        return {
            "provider": self.provider_id,
            "model": self.model,
            "turns": len(self.turns),
        }
