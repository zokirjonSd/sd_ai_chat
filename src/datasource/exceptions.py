"""Datasource exceptions."""

from __future__ import annotations

from src.constants import ErrorCode
from src.exceptions import AppError


class DatabaseUnavailable(AppError):
    """Could not connect, or the driver is missing. The message is shown to the user."""

    STATUS_CODE = 400
    CODE = ErrorCode.DATABASE_UNAVAILABLE
    MESSAGE = "Could not reach the database"


class UnsafeSQLError(AppError):
    """Generated SQL failed validation.

    **Never show `message` to the user.** It describes the schema and the shape
    of the filter, which is exactly what the guard exists to keep private.
    `src/chat/service.py` logs it and substitutes a generic reply.
    """

    STATUS_CODE = 400
    CODE = ErrorCode.VALIDATION_FAILED
    MESSAGE = "Generated query rejected"


class SchemaOutOfDate(AppError):
    """The query named a table or column the database no longer has.

    Raised instead of a generic failure so the caller can re-read the schema and
    try once more, rather than telling the user the question was unanswerable.
    """

    STATUS_CODE = 409
    CODE = ErrorCode.VALIDATION_FAILED
    MESSAGE = "The schema changed since it was last read"
