"""Error codes shared across domains.

`code` is the stable contract for the JSON endpoints; `message` is prose that may
change. The chat UI branches on `code`.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    SERVER_ERROR = "server_error"
    VALIDATION_FAILED = "validation_failed"
    NOT_FOUND = "not_found"
    SETUP_INCOMPLETE = "setup_incomplete"
    PROVIDER_AUTH_FAILED = "provider_auth_failed"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_RATE_LIMITED = "provider_rate_limited"
    DATABASE_UNAVAILABLE = "database_unavailable"
