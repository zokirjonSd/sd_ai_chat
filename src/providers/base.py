"""The interface every vendor adapter implements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str
    recommended: bool = False
    supports_effort: bool = False


@runtime_checkable
class Provider(Protocol):
    """One vendor.

    Three things are normalised behind this interface, and each matters to the
    pipeline:

    1. **Structured output.** Agent 1 fails closed, so it depends on getting
       parseable JSON back. Every vendor spells this differently.
    2. **Refusals.** All vendors signal a decline differently; all adapters
       raise `ProviderRefusal`.
    3. **Prompt caching.** Only Anthropic takes an explicit cache marker. The
       others cache prefixes implicitly, so the rule is the same either way:
       keep system prompts byte-stable, put volatile content in the user turn.
    """

    id: str
    label: str
    key_hint: str

    def is_available(self) -> bool:
        """False when the vendor SDK is not installed."""

    def list_models(self, api_key: str) -> list[ModelInfo]:
        """Live model list. Raises ProviderAuthError on a bad key."""

    def complete(
        self,
        *,
        api_key: str,
        model: str,
        system: str,
        user: str,
        max_tokens: int,
        effort: str = "medium",
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        """One request, one text answer. Raises ProviderRefusal on a decline."""
