"""Shared Anthropic client plumbing for the three agents."""

from __future__ import annotations

from functools import lru_cache
from typing import Any


class AgentRefusal(RuntimeError):
    """Claude's safety classifiers declined the request (stop_reason == 'refusal')."""

    def __init__(self, category: str | None) -> None:
        super().__init__(f"model declined the request (category={category})")
        self.category = category


@lru_cache(maxsize=1)
def client():
    """Built on first use, not at import, so importing an agent needs no credentials.

    The zero-arg constructor resolves credentials from ANTHROPIC_API_KEY, then
    ANTHROPIC_AUTH_TOKEN, then an `ant auth login` profile.
    """
    import anthropic  # noqa: PLC0415 -- deferred so import-time stays cheap

    return anthropic.Anthropic()


def call(
    *,
    model: str,
    system: list[dict[str, Any]] | str,
    user_content: str,
    max_tokens: int,
    effort: str,
    output_format: dict[str, Any] | None = None,
) -> str:
    """One request, one text answer. Raises AgentRefusal on a policy decline."""
    output_config: dict[str, Any] = {"effort": effort}
    if output_format is not None:
        output_config["format"] = output_format

    response = client().messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        output_config=output_config,
        messages=[{"role": "user", "content": user_content}],
    )

    # Opus 5 can decline with HTTP 200 and an empty/partial content list --
    # check this before touching content.
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None)
        raise AgentRefusal(category)

    return "".join(
        block.text for block in response.content if block.type == "text"
    ).strip()


def cached_system(text: str) -> list[dict[str, Any]]:
    """A system prompt that stays byte-identical, marked for prompt caching."""
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]
