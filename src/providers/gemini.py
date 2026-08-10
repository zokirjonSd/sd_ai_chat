"""Google Gemini provider."""

from __future__ import annotations

import importlib.util
import re
from typing import Any

from src.providers.base import ModelInfo
from src.providers.exceptions import (
    ProviderAuthError,
    ProviderError,
    ProviderModelUnavailable,
    ProviderRateLimited,
    ProviderRefusal,
)

# Models that answer generateContent but are not text chat models. "image"
# catches the generation variants (gemini-3-pro-image); without it one of them
# sorts to the top of the picker as a recommendation.
_EXCLUDE = (
    "embedding",
    "aqa",
    "imagen",
    "veo",
    "tts",
    "live",
    "vision",
    "image",
    "computer-use",
    "robotics",
    "guard",
)

# thinking_config is a 2.5-and-later feature. Only a fallback: the API reports
# it per model, and that is read first.
_EFFORT_MARKERS = ("gemini-2.5", "gemini-3")
_THINKING_BUDGET = {"low": 512, "medium": 4096, "high": 16384}

# Google keeps retired models in ListModels and says so in the description, then
# answers 404 for them -- or, on the free tier, 429 with `limit: 0`. Either way
# the user finds out by picking one and watching setup fail, which is the worst
# possible time. The word is in the text long before the key stops working.
_RETIRED_WORDS = ("deprecat", "retired", "discontinued", "no longer")

# How many generations back to offer. Two keeps the current one and the one
# before it, which is what a key issued today can generally still call.
_KEEP_GENERATIONS = 2

# `gemini-2.5-flash` -> 2.5, `gemini-3-pro-preview` -> 3.0. The aliases
# (`gemini-flash-latest`) carry no number and are handled separately.
_GENERATION_RE = re.compile(r"^gemini-(\d+)(?:\.(\d+))?\b")

# finish_reason values that mean "the model declined", not "something broke".
_REFUSAL_REASONS = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


def _generation(model_id: str) -> float | None:
    found = _GENERATION_RE.match(model_id)
    if not found:
        return None
    return float(f"{found.group(1)}.{found.group(2) or 0}")


def to_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Adapt a JSON Schema for `response_json_schema`.

    That field takes standard JSON Schema, so almost nothing needs translating --
    but Gemini rejects `additionalProperties`, so it is stripped recursively.
    """
    if not isinstance(schema, dict):
        return schema
    out = {
        key: (
            to_gemini_schema(value)
            if isinstance(value, dict)
            else [to_gemini_schema(v) for v in value]
            if isinstance(value, list)
            else value
        )
        for key, value in schema.items()
        if key != "additionalProperties"
    }
    return out


class GeminiProvider:
    id = "gemini"
    label = "Google (Gemini)"
    key_hint = "AIza..."

    def is_available(self) -> bool:
        return importlib.util.find_spec("google.genai") is not None

    def _client(self, api_key: str):
        """Build a client.

        **Bind the result to a local before using it.** `genai.Client` closes its
        underlying httpx client when it is garbage-collected, and a temporary
        (`self._client(key).models.list()`) can be collected before the request
        goes out -- which surfaces as `RuntimeError: Cannot send a request, as
        the client has been closed`, not as anything resembling a network error.
        """
        from google import genai

        return genai.Client(api_key=api_key)

    @staticmethod
    def _wrap(exc: Exception) -> ProviderError:
        code = getattr(exc, "code", None)
        message = str(getattr(exc, "message", exc))
        if code in (401, 403):
            return ProviderAuthError("Google rejected this API key.")
        if code == 404:
            # Google retires models for *new* keys while still listing them, so
            # a 404 here means "not available to you", not "typo".
            return ProviderModelUnavailable(
                f"Google will not serve this model to this key: {message.split('.')[0]}."
            )
        if code == 429:
            # The free tier reports an unavailable model as `limit: 0` rather
            # than as a 404, so "quota exceeded" often means "not on this plan".
            hint = (
                " This model is not available on the free tier — try a Flash model."
                if "limit: 0" in message
                else " Wait a moment and try again."
            )
            return ProviderRateLimited(f"Gemini quota exceeded.{hint}")
        return ProviderError(f"Gemini error {code}: {message}")

    def list_models(self, api_key: str) -> list[ModelInfo]:
        from google.genai import errors as gerr

        client = self._client(api_key)
        try:
            raw = list(client.models.list())
        except gerr.APIError as exc:
            raise self._wrap(exc) from exc

        return self._usable(raw)

    def _usable(self, raw: list) -> list[ModelInfo]:
        """The models this key can actually be expected to answer with.

        `ListModels` returns everything Google has ever published on this
        endpoint, including generations it will no longer serve to a new key --
        which it reports as a 404, or on the free tier as a 429 with `limit: 0`.
        Offering those means the person picks one, setup fails, and they pick
        again until something works. Two live signals narrow it, neither of them
        a hardcoded list of names:

        1. **The description says so.** A retired model is described as retired
           long before it stops answering.
        2. **It is not from an old generation.** Only the newest generations are
           kept, worked out from the list itself -- so when Google ships the
           next one this moves on its own.

        `-latest` aliases are always kept: they point at whatever Google is
        serving today, which is exactly what survives a retirement.
        """
        candidates = []
        for m in raw:
            actions = getattr(m, "supported_actions", None) or []
            if "generateContent" not in actions:
                continue
            model_id = (m.name or "").removeprefix("models/")
            if not model_id.startswith("gemini") or any(x in model_id for x in _EXCLUDE):
                continue
            described = (getattr(m, "description", "") or "").lower()
            if any(word in described for word in _RETIRED_WORDS):
                continue
            candidates.append((model_id, m))

        generations = {g for mid, _ in candidates if (g := _generation(mid)) is not None}
        # Keep the newest few. A generation is a step of 0.5 here (2.0, 2.5, 3),
        # so this is the current one and roughly the year before it. Sliced
        # rather than indexed: a key that can see only one generation is normal,
        # and indexing `[-2]` into a list of one raises rather than keeping it.
        newest = sorted(generations)[-_KEEP_GENERATIONS:]
        floor = newest[0] if newest else 0.0

        models = []
        for model_id, m in candidates:
            generation = _generation(model_id)
            if generation is not None and generation < floor:
                continue
            thinking = getattr(m, "thinking", None)
            models.append(
                ModelInfo(
                    id=model_id,
                    label=m.display_name or model_id,
                    # `-latest` aliases track whatever Google currently serves,
                    # so they survive the retirements that leave a pinned
                    # version listed but un-callable. Recommend them first.
                    recommended="latest" in model_id
                    or ("pro" in model_id and "preview" not in model_id),
                    # The API says whether the model thinks; the name is only a
                    # fallback for an SDK too old to report it.
                    supports_effort=bool(thinking)
                    if thinking is not None
                    else model_id.startswith(_EFFORT_MARKERS),
                )
            )
        if not models:
            raise ProviderError("This key has no content-generating models available.")
        return sorted(models, key=lambda m: (not m.recommended, "latest" not in m.id, m.id))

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
        from google.genai import errors as gerr
        from google.genai import types

        config: dict[str, Any] = {
            "system_instruction": system,
            "max_output_tokens": max_tokens,
        }
        if model.startswith(_EFFORT_MARKERS):
            config["thinking_config"] = types.ThinkingConfig(
                thinking_budget=_THINKING_BUDGET.get(effort, 4096)
            )
        if json_schema is not None:
            config["response_mime_type"] = "application/json"
            config["response_json_schema"] = to_gemini_schema(json_schema)

        client = self._client(api_key)
        try:
            response = client.models.generate_content(
                model=model,
                contents=user,
                config=types.GenerateContentConfig(**config),
            )
        except gerr.APIError as exc:
            raise self._wrap(exc) from exc

        # Gemini can decline at two points: the prompt, or the candidate.
        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            raise ProviderRefusal(str(feedback.block_reason))

        candidates = getattr(response, "candidates", None) or []
        if candidates:
            reason = getattr(candidates[0], "finish_reason", None)
            if reason is not None and str(reason).split(".")[-1] in _REFUSAL_REASONS:
                raise ProviderRefusal(str(reason).split(".")[-1])

        return (response.text or "").strip()
