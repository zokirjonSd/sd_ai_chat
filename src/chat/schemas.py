"""Chat API shapes."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from src.agents.schemas import Verdict
from src.chat.constants import Stage
from src.models import CustomModel


class TurnResult(CustomModel):
    """The outcome of one message.

    `answer` is the only field the user ever sees. `sql` and `row_count` feed the
    debug drawer; `verdict` and `rows` stay server-side (the CLI prints them).
    """

    answer: str
    blocked: bool = False
    stage: Stage = Stage.DONE
    sql: str | None = None
    row_count: int = 0
    total: int | None = None  # rows the query would return without the cap
    offset: int = 0
    tables: list[str] = Field(default_factory=list)  # what the router picked
    setup_error: str | None = None  # a key/DB problem the user must go fix

    verdict: Verdict | None = Field(default=None, exclude=True)
    rows: list[dict[str, Any]] = Field(default_factory=list, exclude=True)


class ChatResponse(CustomModel):
    """What POST /api/chat returns."""

    answer: str
    blocked: bool
    stage: Stage
    sql: str | None
    row_count: int
    total: int | None
    offset: int
    tables: list[str]
    setup_error: str | None
