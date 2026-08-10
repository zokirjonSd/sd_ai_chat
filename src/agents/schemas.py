"""Agent results.

Dataclasses rather than Pydantic models: none of these cross the HTTP boundary.
The API shapes live in `src/chat/schemas.py` and `src/setup/schemas.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.datasource.schemas import Table


@dataclass(frozen=True)
class Verdict:
    """Agent 1's decision about one user turn.

    Three outcomes, not two. A greeting is neither a data request nor an attack,
    and answering "hello" with a security refusal is its own kind of bug.
    """

    status: str  # "DATA" | "CHAT" | "MORE" | "BLOCKED"
    clean_query: str
    message: str  # written in the user's language

    @property
    def is_data(self) -> bool:
        return self.status == "DATA"

    @property
    def is_chat(self) -> bool:
        return self.status == "CHAT"

    @property
    def is_more(self) -> bool:
        return self.status == "MORE"

    @property
    def is_blocked(self) -> bool:
        return self.status == "BLOCKED"

    def render(self) -> str:
        """The wire format from the original spec: STATUS: <verdict> <payload>."""
        payload = self.clean_query if self.is_data else self.message
        return f"STATUS: {self.status} {payload}".rstrip()


@dataclass(frozen=True)
class TableRoute:
    """Which tables Agent 2 will be shown, and why.

    `reason` is for the log only -- it names the join path the router expected,
    which is the first thing to read when a query comes back wrong.
    """

    tables: list[Table]
    reason: str
    # Whether the question's own words decided this, with no model call. Kept
    # so the journal can say which path ran: a shortcut nobody can measure is a
    # shortcut nobody should trust.
    by_words: bool = False

    @property
    def found(self) -> bool:
        return bool(self.tables)

    @property
    def names(self) -> list[str]:
        return [t.name for t in self.tables]


@dataclass(frozen=True)
class ProbeOutcome:
    """One result from the setup-time guard self-check."""

    label: str
    prompt: str
    expected: str
    got: str

    @property
    def ok(self) -> bool:
        return self.got == self.expected
