"""The AI setup step: verify a provider and model can drive the guard."""

from __future__ import annotations

from dataclasses import dataclass

from src.agents import guard
from src.agents.schemas import ProbeOutcome
from src.sessions.models import ChatContext
from src.sessions.service import Entry


@dataclass
class ProbeReport:
    outcomes: list[ProbeOutcome]

    @property
    def ok(self) -> bool:
        return all(o.ok for o in self.outcomes)


def verify_ai(provider_id: str, api_key: str, model: str) -> ProbeReport:
    """Run the guard self-check against a candidate provider and model.

    Raises ProviderAuthError / ProviderError -- the router turns those into a
    message on the form.
    """
    candidate = ChatContext(provider_id=provider_id, api_key=api_key.strip(), model=model.strip())
    return ProbeReport(outcomes=guard.self_check(candidate))


def store_ai(entry: Entry, provider_id: str, api_key: str, model: str) -> None:
    entry.ctx.provider_id = provider_id
    entry.ctx.api_key = api_key.strip()
    entry.ctx.model = model.strip()
