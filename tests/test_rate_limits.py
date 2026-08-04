"""A quota error must never be reported as a blocked question.

`guard.analyze()` fails closed, so every provider error it swallows comes back
as "your question was rejected". For a 429 that is actively misleading: at setup
it blames the model for being unable to drive the security filter, and in chat it
tells the user their wording was refused. Both send them off debugging the wrong
thing while the real cause is an exhausted quota.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src import providers
from src.agents import guard
from src.sessions.models import ChatContext
from tests.conftest import GOOD_KEY, FakeProvider

AI_FORM = {"provider": "fake", "api_key": GOOD_KEY, "model": "fake-large"}


@pytest.fixture
def throttled(provider: FakeProvider, monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    """A provider whose completions are all rate limited."""

    def throttle(**kwargs):
        raise providers.ProviderRateLimited("Quota exceeded. Wait a moment and try again.")

    monkeypatch.setattr(provider, "complete", throttle)
    return provider


def test_guard_reraises_instead_of_blocking(throttled: FakeProvider):
    ctx = ChatContext(provider_id="fake", api_key=GOOD_KEY, model="fake-large")
    with pytest.raises(providers.ProviderRateLimited):
        guard.analyze(ctx, "Show me the latest sales")


def test_setup_names_the_quota_not_the_model(client: TestClient, throttled: FakeProvider):
    response = client.post("/setup/ai", data=AI_FORM)
    assert response.status_code == 200
    assert "Quota exceeded" in response.text
    assert "cannot drive the security filter" not in response.text


def test_chat_reports_the_quota_and_does_not_send_the_user_back_to_setup(
    ready_client: TestClient, throttled: FakeProvider
):
    body = ready_client.post("/api/chat", data={"message": "Show me every customer"}).json()
    assert "Quota exceeded" in body["answer"]
    assert body["blocked"] is False
    # Waiting fixes this; re-running the wizard does not.
    assert body["setup_error"] is None


def test_auth_error_still_sends_the_user_back_to_setup(
    ready_client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
):
    """The contrast case: a bad key *is* a setup problem."""

    def reject(**kwargs):
        raise providers.ProviderAuthError("Fake rejected this API key.")

    monkeypatch.setattr(provider, "complete", reject)
    body = ready_client.post("/api/chat", data={"message": "Show me every customer"}).json()
    assert body["setup_error"]
