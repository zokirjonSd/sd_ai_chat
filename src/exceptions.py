"""Base exceptions. Domain exceptions subclass these."""

from __future__ import annotations

from src.constants import ErrorCode


class AppError(Exception):
    """Base for every error the app renders.

    Handlers in `src/error_handlers.py` turn this into the JSON envelope:

        {"error": {"code": ..., "message": ...}}

    `code` is the contract; `message` is prose and may change.
    """

    STATUS_CODE = 500
    CODE: str = ErrorCode.SERVER_ERROR
    MESSAGE = "Something went wrong"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.MESSAGE
        super().__init__(self.message)


class BadRequest(AppError):
    STATUS_CODE = 400
    CODE = ErrorCode.VALIDATION_FAILED
    MESSAGE = "Bad request"


class NotFound(AppError):
    STATUS_CODE = 404
    CODE = ErrorCode.NOT_FOUND
    MESSAGE = "Not found"


class Conflict(AppError):
    STATUS_CODE = 409
    MESSAGE = "Conflict"
