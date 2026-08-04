"""Provider failures, normalised across vendors."""

from __future__ import annotations

from src.constants import ErrorCode
from src.exceptions import AppError


class ProviderError(AppError):
    """Base for every provider failure the app is expected to handle."""

    STATUS_CODE = 502
    CODE = ErrorCode.SERVER_ERROR
    MESSAGE = "The AI provider could not be reached"


class ProviderAuthError(ProviderError):
    """The API key was rejected."""

    STATUS_CODE = 400
    CODE = ErrorCode.PROVIDER_AUTH_FAILED
    MESSAGE = "This API key was rejected"


class ProviderRateLimited(ProviderError):
    """Quota or rate limit hit.

    Kept distinct from every other failure because it is the one the guard must
    not swallow. `analyze()` fails closed on error, so a 429 would otherwise
    read as "your question was blocked" -- and at setup time, as "this model
    cannot drive the security filter", which sends the user off debugging the
    wrong thing entirely.
    """

    STATUS_CODE = 429
    CODE = ErrorCode.PROVIDER_RATE_LIMITED
    MESSAGE = "The AI provider is rate limiting this key"


class ProviderModelUnavailable(ProviderError):
    """The chosen model exists in the listing but this key cannot call it."""

    STATUS_CODE = 400
    CODE = ErrorCode.PROVIDER_UNAVAILABLE
    MESSAGE = "That model is not available to this key"


class ProviderRefusal(ProviderError):
    """The model declined to answer.

    A normal outcome, not a transport failure. Callers decide what it means:
    the guard treats it as a block, the responder as a fallback message.
    """

    MESSAGE = "The model declined the request"

    def __init__(self, reason: str | None = None) -> None:
        super().__init__(f"{self.MESSAGE} ({reason or 'no reason given'})")
        self.reason = reason


class ProviderUnavailable(ProviderError):
    """The vendor SDK is not installed."""

    STATUS_CODE = 400
    CODE = ErrorCode.PROVIDER_UNAVAILABLE
    MESSAGE = "That provider's SDK is not installed"
