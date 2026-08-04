"""Provider registry.

The agents talk to this package, never to a vendor SDK directly.

SDKs are imported lazily inside each adapter. A provider whose SDK is not
installed is simply absent from `available()` rather than breaking the app at
import — that is what makes the vendor extras in `pyproject.toml` optional.
"""

from __future__ import annotations

from src.providers.base import ModelInfo, Provider
from src.providers.exceptions import (
    ProviderAuthError,
    ProviderError,
    ProviderModelUnavailable,
    ProviderRateLimited,
    ProviderRefusal,
    ProviderUnavailable,
)


def _registry() -> dict[str, Provider]:
    from src.providers.anthropic import AnthropicProvider
    from src.providers.gemini import GeminiProvider
    from src.providers.openai import OpenAIProvider

    return {p.id: p for p in (AnthropicProvider(), OpenAIProvider(), GeminiProvider())}


def available() -> list[Provider]:
    """Providers whose SDK is installed, in display order."""
    return [p for p in _registry().values() if p.is_available()]


def get(provider_id: str) -> Provider:
    provider = _registry().get(provider_id)
    if provider is None:
        raise ProviderError(f"Unknown provider: {provider_id!r}")
    if not provider.is_available():
        raise ProviderUnavailable(f"{provider.label} SDK is not installed")
    return provider


__all__ = [
    "ModelInfo",
    "Provider",
    "ProviderAuthError",
    "ProviderError",
    "ProviderModelUnavailable",
    "ProviderRateLimited",
    "ProviderRefusal",
    "ProviderUnavailable",
    "available",
    "get",
]
