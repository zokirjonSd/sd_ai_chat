"""Agent exceptions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.exceptions import AppError

if TYPE_CHECKING:  # pragma: no cover - types only
    from src.datasource.lookup import LookupRequest


class NeedsLookup(Exception):  # noqa: N818 - a request, not a failure
    """The agent wants to know what a value looks like before filtering on it.

    Carries what it asked for, already parsed. Whether the request is *allowed*
    is decided in `datasource/lookup.py` against the tables this question was
    routed to -- never here, and never by the model.
    """

    def __init__(self, request: LookupRequest) -> None:
        super().__init__(f"lookup {request.table}.{request.column} ~ {request.text!r}")
        self.request = request


class SchemaCannotAnswer(AppError):
    """Agent 2 reported the question is unanswerable from the provided schema.

    Not a failure: the model did its job and said so. `src/chat/service.py`
    turns this into a plain "I don't have that" reply.
    """

    STATUS_CODE = 200
    MESSAGE = "The connected schema cannot answer that question"
