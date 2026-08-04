---
name: fastapi-testing
description: Test conventions — httpx AsyncClient with ASGITransport, dependency_overrides instead of monkeypatching, and using a real database rather than mocks. Use when writing or fixing tests, adding a fixture to conftest.py, or deciding how to fake auth or an external service in a test.
---

# Testing

Async client from day one. `pytest-asyncio` runs in `asyncio_mode = "auto"` (see
`pyproject.toml`), so `async def test_*` needs no marker.

```python
# tests/conftest.py — already set up
@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
```

`httpx.AsyncClient` + `ASGITransport` is the supported path. **Not**
`async_asgi_testclient` — unmaintained.

## Swap dependencies, don't monkeypatch

FastAPI has a first-class mechanism. Use it — monkeypatching internals breaks the moment
someone refactors.

```python
from src.auth.dependencies import parse_jwt_data
from src.main import app


@pytest.fixture
def _as_user():
    app.dependency_overrides[parse_jwt_data] = lambda: {"user_id": "..."}
    yield
    app.dependency_overrides.clear()          # always clear — app is module-global
```

The teardown matters: `app` is shared across the test session, so a leaked override
silently contaminates every later test.

## Don't mock the database

Mock/prod divergence eventually fires in prod, and it fires in the query layer — exactly
what a DB mock stubs out. Use a real Postgres (the `db` service in `docker-compose.yml`, or
testcontainers) against an ephemeral schema.

`dependency_overrides` is for **auth and third-party services** — things that are slow,
paid, or external. Not for your own storage.

## Shape

Arrange / act / assert, one behavior per test. Assert on status code **and** body — a test
that only checks `200` passes when the payload is wrong.

Full rationale: `docs/fastapi-best-practices.md` (Set tests client async from day 0).
