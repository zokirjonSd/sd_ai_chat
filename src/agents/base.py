"""Shared plumbing: routes every agent call through the provider layer."""

from __future__ import annotations

from typing import Any

from src import providers
from src.sessions.models import ChatContext


def call(
    ctx: ChatContext,
    *,
    system: str,
    user: str,
    max_tokens: int,
    effort: str,
    json_schema: dict[str, Any] | None = None,
) -> str:
    """One request, one text answer, using this session's provider and key.

    Raises `ProviderRefusal` when the model declines, `ProviderAuthError` when
    the key is rejected, and `ProviderError` for anything else.
    """
    return providers.get(ctx.provider_id).complete(
        api_key=ctx.api_key,
        model=ctx.model,
        system=system,
        user=user,
        max_tokens=max_tokens,
        effort=effort,
        json_schema=json_schema,
    )


def history_block(tag: str, lines: list[str]) -> str:
    """Render conversation history for a user turn.

    History goes in the user turn, never the system prompt: the system prompt is
    the cached prefix, and appending to it every turn would re-bill the whole
    thing on every message.
    """
    if not lines:
        return ""
    body = "\n".join(lines)
    return f"<{tag}>\n{body}\n</{tag}>\n\n"
