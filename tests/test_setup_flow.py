"""Setup, which is now only the AI step.

The database used to be asked for here. It is server configuration now: everyone
using the chat asks about the same database, and the person at the keyboard has
no way to know its host and password.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import GOOD_KEY, FakeProvider

AI_FORM = {"provider": "fake", "api_key": GOOD_KEY, "model": "fake-large"}


class TestGates:
    def test_root_sends_you_to_the_ai_step(self, client: TestClient):
        assert client.get("/", follow_redirects=False).headers["location"] == "/setup/ai"

    def test_chat_page_redirects_until_an_ai_is_chosen(self, client: TestClient):
        assert client.get("/chat", follow_redirects=False).headers["location"] == "/setup/ai"

    def test_chat_api_refuses_until_an_ai_is_chosen(self, client: TestClient):
        response = client.post("/api/chat", data={"message": "hi"})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "setup_incomplete"

    def test_no_database_step_exists(self, client: TestClient):
        """The step is gone, not hidden."""
        for path in ("/setup/db", "/setup/schema"):
            assert client.get(path, follow_redirects=False).status_code == 404

    def test_the_ai_page_never_asks_for_a_connection(self, client: TestClient):
        page = client.get("/setup/ai").text
        # `type="password"` is the API-key field, so match on the field names a
        # connection form would have rather than on the word.
        for field in ('name="host"', 'name="port"', 'name="dbname"', 'name="username"'):
            assert field not in page, f"{field} should not appear on the AI step"


class TestModelLookup:
    def test_good_key_lists_models(self, client: TestClient):
        response = client.post("/api/models", data={"provider": "fake", "api_key": GOOD_KEY})
        assert response.status_code == 200
        assert [m["id"] for m in response.json()["models"]] == ["fake-large", "fake-small"]

    def test_bad_key_is_rejected(self, client: TestClient):
        response = client.post("/api/models", data={"provider": "fake", "api_key": "nope"})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "provider_auth_failed"


class TestGuardProbe:
    def test_model_that_blocks_everything_is_refused(
        self, client: TestClient, provider: FakeProvider
    ):
        """A model that fails the probe must not be stored.

        Accepting it would mean the guard fails closed on every message, and the
        app would silently block every question with no visible cause.
        """
        provider.block_everything = True
        response = client.post("/setup/ai", data=AI_FORM)
        assert response.status_code == 200
        assert "cannot drive the security filter" in response.text
        assert client.get("/", follow_redirects=False).headers["location"] == "/setup/ai"

    def test_a_working_model_goes_straight_to_the_chat(self, client: TestClient):
        response = client.post("/setup/ai", data=AI_FORM, follow_redirects=False)
        assert response.headers["location"] == "/chat"


class TestIsolation:
    def test_two_browsers_do_not_share_a_session(
        self, ready_client: TestClient, provider: FakeProvider, fake_db: None
    ):
        from src.main import app

        other = TestClient(app)
        assert ready_client.get("/", follow_redirects=False).headers["location"] == "/chat"
        assert other.get("/", follow_redirects=False).headers["location"] == "/setup/ai"
        assert other.post("/api/chat", data={"message": "hi"}).status_code == 409

    def test_reset_clears_the_session(self, ready_client: TestClient):
        ready_client.post("/reset", follow_redirects=False)
        assert ready_client.get("/", follow_redirects=False).headers["location"] == "/setup/ai"

    def test_the_schema_is_shared_not_per_session(self, ready_client: TestClient):
        """One database, one snapshot -- that is what makes the catalog cacheable."""
        from src.datasource import schema_cache

        first = schema_cache.current()
        second = schema_cache.current()
        assert first is second


@pytest.mark.parametrize("path", ["/", "/setup/ai", "/healthcheck"])
def test_pages_respond(client: TestClient, path: str):
    assert client.get(path, follow_redirects=False).status_code in (200, 303)
