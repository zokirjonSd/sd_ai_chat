"""Agent exceptions."""

from __future__ import annotations

from src.exceptions import AppError


class SchemaCannotAnswer(AppError):
    """Agent 2 reported the question is unanswerable from the provided schema.

    Not a failure: the model did its job and said so. `src/chat/service.py`
    turns this into a plain "I don't have that" reply.
    """

    STATUS_CODE = 200
    MESSAGE = "The connected schema cannot answer that question"
