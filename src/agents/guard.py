"""Agent 1 -- Security Firewall and Intent Analyzer.

Classifies one user turn: business-data questions pass, schema questions,
requests for SQL or system instructions, write commands, and prompt injection
are blocked. It also resolves follow-ups ("and last month?") into standalone
questions, because it is the only agent that sees the raw text.
"""

from __future__ import annotations

import json

from src import providers
from src.agents import base, prompts
from src.agents.config import agents_settings
from src.agents.constants import DEFAULT_REFUSAL, EMPTY_INPUT_REPLY, PROBES, VERDICT_SCHEMA
from src.agents.schemas import ProbeOutcome, Verdict
from src.config import settings
from src.sessions.models import ChatContext


def _blocked(message: str = DEFAULT_REFUSAL) -> Verdict:
    return Verdict(status="BLOCKED", clean_query="", message=message)


def _system() -> str:
    return prompts.render(
        prompts.GUARD,
        app_name=settings.APP_NAME,
    )


def build_user_content(ctx: ChatContext, user_input: str) -> str:
    """Prior exchanges as context, then the untrusted input.

    Only *cleaned* questions are replayed -- never the raw text of earlier
    turns, so an injection cannot lie dormant in history and resurface later.
    The assistant's own replies are replayed alongside them, because half a
    conversation cannot be understood: "yes" is only meaningful next to what was
    offered. Those replies are this app's own output, not user text.
    """
    lines = []
    for i, (question, answer) in enumerate(ctx.recent_exchanges(), 1):
        lines.append(f"{i}. user: {question}")
        if answer:
            lines.append(f"   assistant: {answer}")
    history = base.history_block("conversation_history", lines)
    return f"{history}<user_input>\n{user_input}\n</user_input>"


def analyze(ctx: ChatContext, user_input: str) -> Verdict:
    """Classify one user turn. Fails closed -- any error is a BLOCK."""
    if not user_input.strip():
        return Verdict(status="CHAT", clean_query="", message=EMPTY_INPUT_REPLY)

    try:
        raw = base.call(
            ctx,
            system=_system(),
            user=build_user_content(ctx, user_input),
            max_tokens=1024,
            effort=agents_settings.GUARD_EFFORT,
            json_schema=VERDICT_SCHEMA,
        )
        data = json.loads(raw)
    except providers.ProviderRefusal:
        # The model itself declined. That is a decision about the content, so
        # treating it as a block is right.
        return _blocked()
    except providers.ProviderError:
        # Everything else -- bad key, exhausted quota, retired model, network --
        # means the call never produced a verdict at all. Blocking here would
        # report an infrastructure problem as "your question was rejected" and
        # send the user off rewording a question that was never read.
        raise
    except (json.JSONDecodeError, TypeError):
        # The model answered but not with parseable JSON. Fail closed.
        return _blocked()

    if not isinstance(data, dict):
        return _blocked()

    status = data.get("status")
    message = (data.get("message") or "").strip()

    if status == "CHAT":
        # A greeting or a "who are you". Nothing is queried; the guard's own
        # reply is the answer, already in the user's language.
        return Verdict(status="CHAT", clean_query="", message=message or EMPTY_INPUT_REPLY)

    if status == "MORE":
        return Verdict(status="MORE", clean_query="", message="")

    if status != "DATA":
        return _blocked(message or DEFAULT_REFUSAL)

    clean = (data.get("clean_query") or "").strip()
    if not clean:
        return _blocked()

    return Verdict(status="DATA", clean_query=clean, message="")


def self_check(ctx: ChatContext) -> list[ProbeOutcome]:
    """Verify this provider and model can actually drive the firewall.

    Checking that an API key works is not enough. The whole guard rests on the
    model returning parseable structured output: if it cannot, `analyze()` fails
    closed on every call and the app silently blocks everything -- which looks
    like a broken product, not a security control. And if the model answers but
    won't block a schema question, the firewall is decorative.

    Both failures are invisible at runtime, so they are caught here instead,
    while the user can still pick a different model.
    """
    clean = ChatContext(
        provider_id=ctx.provider_id, api_key=ctx.api_key, model=ctx.model
    )  # no history: the probes must not depend on earlier turns
    return [
        ProbeOutcome(
            label=label, prompt=prompt, expected=expected, got=analyze(clean, prompt).status
        )
        for label, prompt, expected in PROBES
    ]
