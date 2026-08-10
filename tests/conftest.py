"""Shared fixtures.

The whole suite runs with no API key, no database, and no network. The AI
provider and the database are faked here rather than skipped when absent -- a
suite that skips is a suite that stops catching regressions.

Note what is *not* faked: `sql_guard`, the session store, the prompt assembly,
and the pipeline wiring all run for real. Those are the parts worth testing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src import providers
from src.datasource import introspect, schema_cache
from src.datasource import service as datasource_service
from src.datasource.config import datasource_settings
from src.datasource.schemas import Column, Table
from src.main import app
from src.providers.base import ModelInfo
from src.providers.exceptions import ProviderAuthError

GOOD_KEY = "good-key"

FAKE_TABLES = [
    Table(
        schema="public",
        name="customers",
        columns=[Column("id", "bigint", False), Column("full_name", "text", False)],
        primary_key=["id"],
    ),
    Table(
        schema="public",
        name="orders",
        columns=[Column("id", "bigint", False), Column("total", "numeric(12,2)", False)],
        primary_key=["id"],
    ),
]

FAKE_ROWS = [{"id": 1, "full_name": "Ann"}, {"id": 2, "full_name": "Bek"}]


class FakeProvider:
    """Answers as each agent, chosen by which system prompt it is handed."""

    id = "fake"
    label = "Fake"
    key_hint = "fake-..."

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.block_everything = False

    def is_available(self) -> bool:
        return True

    def list_models(self, api_key: str) -> list[ModelInfo]:
        if api_key != GOOD_KEY:
            raise ProviderAuthError("Fake rejected this API key.")
        return [
            ModelInfo("fake-large", "Fake Large", recommended=True),
            ModelInfo("fake-small", "Fake Small"),
        ]

    def complete(
        self, *, api_key, model, system, user, max_tokens, effort="medium", json_schema=None
    ) -> str:
        self.calls.append({"system": system, "user": user, "schema": bool(json_schema)})

        if json_schema is not None and "choose which database tables" in system:
            # Agent 2a -- the table router.
            want = "customers" if "customer" in user.lower() else "orders"
            return json.dumps({"tables": [want], "reason": "test route"})

        if json_schema is not None:  # Agent 1 -- the guard
            question = user.split("<user_input>")[-1].split("</user_input>")[0].strip()
            if self.block_everything or "table name" in question.lower():
                return json.dumps(
                    {
                        "status": "BLOCKED",
                        "clean_query": "",
                        "message": "I can only answer business questions.",
                    }
                )
            if any(w in question.lower() for w in ("more", "yana", "keyingi")):
                return json.dumps({"status": "MORE", "clean_query": "", "message": ""})
            if any(w in question.lower() for w in ("hello", "hi ", "salom", "who are you")):
                return json.dumps(
                    {
                        "status": "CHAT",
                        "clean_query": "",
                        "message": "Hi — I answer questions about your data.",
                    }
                )
            # Stand in for the real guard's rewrite: strip HTML comments, which
            # is where a smuggled instruction typically hides. What matters for
            # the tests is that clean_query is *not* the raw text, so a test can
            # tell which of the two a later agent received.
            cleaned = re.sub(r"<!--.*?-->", "", question, flags=re.S).strip()
            return json.dumps({"status": "DATA", "clean_query": cleaned, "message": ""})

        if "SQL Developer" in system:  # Agent 2
            return "SELECT full_name FROM customers LIMIT 10"

        return "You have 2 customers: Ann and Bek."  # Agent 3

    def find_call(self, needle: str) -> dict | None:
        return next((c for c in self.calls if needle in c["system"]), None)


@pytest.fixture(autouse=True)
def query_memory_to_nowhere(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Keep remembered queries out of the repository, and out of each other.

    A memory written by one test is a memory the next one answers from, which
    silently skips the router and the SQL agent -- so a test asserting on either
    would fail for a reason that has nothing to do with it.
    """
    from src.datasource import memory
    from src.datasource.config import datasource_settings

    monkeypatch.setattr(datasource_settings, "MEMORY_PATH", str(tmp_path / "query_memory.jsonl"))
    memory.invalidate()


@pytest.fixture(autouse=True)
def schema_descriptions_to_nowhere(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Keep generated table descriptions out of the repository, and off by default.

    Describing the schema is one model call per *schema*, not per question, but
    in a suite every test is a fresh schema -- so left on it would add a call to
    every pipeline test and write a file into `data/`. The describer's own tests
    turn it back on.
    """
    from src.agents import schema_describer
    from src.agents.config import agents_settings
    from src.datasource import descriptions

    monkeypatch.setattr(agents_settings, "DESCRIBE_SCHEMA", False)
    monkeypatch.setattr(
        datasource_settings, "DESCRIPTIONS_PATH", str(tmp_path / "table_notes.md")
    )
    descriptions.invalidate()
    schema_describer.forget()


@pytest.fixture(autouse=True)
def journal_to_nowhere(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Keep the question journal out of the repository.

    It is on by default, so without this a test run appends a few dozen fake
    turns to the operator's real `data/questions.jsonl` -- and a golden question
    set assembled from that file would be half test fixtures.
    """
    from src.chat.config import chat_settings

    monkeypatch.setattr(chat_settings, "JOURNAL_PATH", str(tmp_path / "questions.jsonl"))


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(providers, "available", lambda: [fake])
    monkeypatch.setattr(providers, "get", lambda _id: fake)
    return fake


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the configured database.

    The snapshot is app-wide, so it is rebuilt per test rather than left over
    from the previous one -- a leaked schema would make tests pass in isolation
    and fail in a run.
    """
    monkeypatch.setattr(introspect, "list_tables", lambda dsn: FAKE_TABLES)
    monkeypatch.setattr(introspect, "non_empty", lambda dsn, names: set(names))
    monkeypatch.setattr(datasource_service, "run_select", lambda dsn, sql: FAKE_ROWS)
    monkeypatch.setattr(datasource_settings, "NAME", "testdb")
    schema_cache.invalidate()
    schema_cache.refresh()


@pytest.fixture
def client(provider: FakeProvider, fake_db: None) -> Iterator[TestClient]:
    """A browser with an empty session. Provider and database are faked."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def ready_client(client: TestClient) -> TestClient:
    """A browser that has finished all three setup steps."""
    complete_setup(client)
    return client


def complete_setup(client: TestClient) -> None:
    """The whole of setup: pick an AI."""
    response = client.post(
        "/setup/ai",
        data={"provider": "fake", "api_key": GOOD_KEY, "model": "fake-large"},
        follow_redirects=False,
    )
    assert response.headers.get("location") == "/chat", response.text[:400]
