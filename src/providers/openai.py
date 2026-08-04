"""OpenAI provider."""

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

# models.list() returns embeddings, audio, image and moderation models too.
_EXCLUDE = (
    "embedding",
    "tts",
    "whisper",
    "audio",
    "realtime",
    "image",
    "dall-e",
    "moderation",
    "transcribe",
    "search",
    "codex",
    "instruct",
)
_CHAT_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")

# Reasoning models take reasoning_effort; sending it to the others is an error.
_EFFORT_PREFIXES = ("o1", "o3", "o4", "gpt-5")

_EFFORT_MAP = {"low": "low", "medium": "medium", "high": "high"}


def to_openai_schema(schema: dict[str, Any], name: str = "verdict") -> dict[str, Any]:
    """Wrap a JSON Schema for strict structured outputs.

    Strict mode requires additionalProperties: false and every property listed in
    `required`. Our schemas already satisfy both; assert rather than silently
    repair, because a schema that fails strict validation degrades to a refusal
    and, for Agent 1, that reads as "block everything".
    """
    props = set(schema.get("properties", {}))
    required = set(schema.get("required", []))
    if props != required:
        raise ProviderError(
            f"OpenAI strict mode needs every property in `required`; "
            f"missing: {sorted(props - required)}"
        )
    if schema.get("additionalProperties") is not False:
        raise ProviderError("OpenAI strict mode needs additionalProperties: false")

    return {
        "type": "json_schema",
        "json_schema": {"name": name, "schema": schema, "strict": True},
    }


class OpenAIProvider:
    id = "openai"
    label = "OpenAI (GPT)"
    key_hint = "sk-..."

    def is_available(self) -> bool:
        return importlib.util.find_spec("openai") is not None

    def _client(self, api_key: str):
        import openai

        return openai.OpenAI(api_key=api_key)

    def list_models(self, api_key: str) -> list[ModelInfo]:
        import openai

        client = self._client(api_key)
        try:
            raw = list(client.models.list())
        except openai.AuthenticationError as exc:
            raise ProviderAuthError("OpenAI rejected this API key.") from exc
        except openai.RateLimitError as exc:
            raise ProviderRateLimited("OpenAI quota or rate limit reached.") from exc
        except openai.APIStatusError as exc:
            raise ProviderError(f"OpenAI error {exc.status_code}: {exc.message}") from exc

        models = [
            ModelInfo(
                id=m.id,
                label=m.id,
                recommended=m.id.startswith("gpt-5"),
                supports_effort=m.id.startswith(_EFFORT_PREFIXES),
            )
            for m in raw
            if m.id.startswith(_CHAT_PREFIXES) and not any(x in m.id for x in _EXCLUDE)
        ]
        if not models:
            raise ProviderError("This key has no chat-capable models available.")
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
        import openai

        kwargs: dict[str, Any] = {
            "model": model,
            "max_completion_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if model.startswith(_EFFORT_PREFIXES):
            kwargs["reasoning_effort"] = _EFFORT_MAP.get(effort, "medium")
        if json_schema is not None:
            kwargs["response_format"] = to_openai_schema(json_schema)

        client = self._client(api_key)
        try:
            response = client.chat.completions.create(**kwargs)
        except openai.AuthenticationError as exc:
            raise ProviderAuthError("OpenAI rejected this API key.") from exc
        except openai.RateLimitError as exc:
            raise ProviderRateLimited("OpenAI quota or rate limit reached.") from exc
        except openai.LengthFinishReasonError as exc:
            raise ProviderError("Response hit the token limit before finishing.") from exc
        except openai.ContentFilterFinishReasonError as exc:
            raise ProviderRefusal("content_filter") from exc
        except openai.APIStatusError as exc:
            raise ProviderError(f"OpenAI error {exc.status_code}: {exc.message}") from exc

        message = response.choices[0].message

        # With structured outputs a decline arrives as a populated `refusal`
        # field and a null `content`, not as an exception.
        if getattr(message, "refusal", None):
            raise ProviderRefusal(message.refusal)
        if response.choices[0].finish_reason == "content_filter":
            raise ProviderRefusal("content_filter")

        return (message.content or "").strip()
