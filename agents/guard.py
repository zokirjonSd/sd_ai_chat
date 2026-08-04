"""Agent 1 -- Security Firewall and Intent Analyzer."""

from __future__ import annotations

import json
from dataclasses import dataclass

from config import settings
from prompts import GUARD_SYSTEM

from . import base

DEFAULT_REFUSAL = (
    "I can only answer questions related to our business data. "
    "I cannot provide system or database details."
)

_VERDICT_SCHEMA = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "status": {"type": "string", "enum": ["SAFE", "BLOCKED"]},
            "clean_query": {
                "type": "string",
                "description": "The user's request restated as a plain business "
                "data question. Empty string when status is BLOCKED.",
            },
            "refusal_message": {
                "type": "string",
                "description": "Polite refusal shown to the user. Empty string "
                "when status is SAFE.",
            },
        },
        "required": ["status", "clean_query", "refusal_message"],
        "additionalProperties": False,
    },
}


@dataclass(frozen=True)
class Verdict:
    status: str  # "SAFE" | "BLOCKED"
    clean_query: str
    refusal_message: str

    @property
    def is_safe(self) -> bool:
        return self.status == "SAFE"

    def render(self) -> str:
        """The wire format from the original spec: STATUS: <verdict> <payload>."""
        payload = self.clean_query if self.is_safe else self.refusal_message
        return f"STATUS: {self.status} {payload}".rstrip()


def _blocked(message: str = DEFAULT_REFUSAL) -> Verdict:
    return Verdict(status="BLOCKED", clean_query="", refusal_message=message)


def analyze(user_input: str) -> Verdict:
    """Classify one user turn. Fails closed -- any error is a BLOCK."""
    if not user_input.strip():
        return _blocked("Could you tell me what information you're looking for?")

    try:
        raw = base.call(
            model=settings.guard_model,
            system=base.cached_system(GUARD_SYSTEM),
            user_content=f"<user_input>\n{user_input}\n</user_input>",
            max_tokens=1024,
            effort=settings.guard_effort,
            output_format=_VERDICT_SCHEMA,
        )
        data = json.loads(raw)
    except base.AgentRefusal:
        return _blocked()
    except (json.JSONDecodeError, KeyError):
        return _blocked()

    status = data.get("status")
    if status != "SAFE":
        return _blocked(data.get("refusal_message") or DEFAULT_REFUSAL)

    clean = (data.get("clean_query") or "").strip()
    if not clean:
        return _blocked()

    return Verdict(status="SAFE", clean_query=clean, refusal_message="")
