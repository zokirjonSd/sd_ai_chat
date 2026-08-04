"""Anthropic provider."""

from __future__ import annotations

import importlib.util
from typing import Any

from src.providers.base import ModelInfo
from src.providers.exceptions import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimited,
    ProviderRefusal,
)

# Shown first in the picker. Anything else the key can see is listed after these.
_RECOMMENDED = {
    "claude-opus-5": "Opus 5 — strongest, most expensive",
    "claude-sonnet-5": "Sonnet 5 — balanced",
    "claude-haiku-4-5": "Haiku 4.5 — fastest, cheapest",
}

# These models reject temperature/top_p and take output_config.effort instead.
_EFFORT_PREFIXES = ("claude-opus-5", "claude-opus-4", "claude-sonnet-5", "claude-fable")


class AnthropicProvider:
    id = "anthropic"
    label = "Anthropic (Claude)"
    key_hint = "sk-ant-..."

    def is_available(self) -> bool:
        return importlib.util.find_spec("anthropic") is not None

    def _client(self, api_key: str):
        import anthropic

        return anthropic.Anthropic(api_key=api_key)

    def list_models(self, api_key: str) -> list[ModelInfo]:
        import anthropic

        client = self._client(api_key)
        try:
            raw = list(client.models.list())
        except anthropic.AuthenticationError as exc:
            raise ProviderAuthError("Anthropic rejected this API key.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderRateLimited("Anthropic rate limit reached.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic error {exc.status_code}: {exc.message}") from exc

        models = [
            ModelInfo(
                id=m.id,
                label=_RECOMMENDED.get(m.id, m.display_name),
                recommended=m.id in _RECOMMENDED,
                supports_effort=m.id.startswith(_EFFORT_PREFIXES),
            )
            for m in raw
        ]
        return sorted(models, key=lambda m: (not m.recommended, m.id))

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
        import anthropic

        # cache_control marks the stable prefix; the caller keeps it byte-stable.
        system_blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

        output_config: dict[str, Any] = {}
        if model.startswith(_EFFORT_PREFIXES):
            output_config["effort"] = effort
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system_blocks,
            "messages": [{"role": "user", "content": user}],
        }
        if output_config:
            kwargs["output_config"] = output_config

        client = self._client(api_key)
        try:
            response = client.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise ProviderAuthError("Anthropic rejected this API key.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderRateLimited("Anthropic rate limit reached.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic error {exc.status_code}: {exc.message}") from exc

        # A decline is HTTP 200 with empty or partial content -- check before reading it.
        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None)
            raise ProviderRefusal(category)

        return "".join(b.text for b in response.content if b.type == "text").strip()
