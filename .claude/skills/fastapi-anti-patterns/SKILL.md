---
name: fastapi-anti-patterns
description: Checklist of common FastAPI mistakes AI agents introduce — blocking calls in async routes, unmaintained libraries, deprecated Pydantic v1 APIs, and coupling errors. Use when reviewing a diff, before committing FastAPI code, or when a change touches routes, dependencies, or database access.
---

# Anti-patterns — check a diff against this

Each row is a real failure mode. Scan changed lines for the left column.

| Anti-pattern | Why it's wrong | Fix |
|---|---|---|
| `requests.get(...)` in `async def` | Blocks the event loop — `requests` is sync | `httpx.AsyncClient`, or `await run_in_threadpool(...)` |
| `time.sleep` / `open()` / sync DB driver in `async def` | Same — blocks the loop | `asyncio.sleep`, `aiofiles`, async driver |
| Sync ORM session in `async def` | Blocks the loop, can deadlock the pool | `AsyncSession` |
| `from jose import jwt` | `python-jose` unmaintained | `import jwt` (PyJWT) |
| `from async_asgi_testclient import TestClient` | Unmaintained | `httpx.AsyncClient` + `ASGITransport` |
| `ConfigDict(json_encoders={...})` | Deprecated in Pydantic v2 | `@field_serializer` / `PlainSerializer` |
| `.dict()`, `.json()`, `parse_obj` | Pydantic v1 API, removed | `.model_dump()`, `.model_dump_json()`, `.model_validate()` |
| `Field(ge=18, default=None)` | Constraint contradicts the default | Required **or** optional, not both |
| `def get_user(id: int = Depends(...))` | Legacy form, default-value gotchas | `Annotated[User, Depends(...)]` |
| `except Exception:` around a route body | Hides bugs, turns 500s into silent 200s | Catch the specific class, raise the domain exception |
| `BackgroundTasks` for anything you'd page on | No retry, dies with the worker | Celery / Arq / RQ |
| Returning a Pydantic model **and** `response_model=` that same class | Model built twice (validate + serialize) | Return dict/ORM row, or drop `response_model` |
| `from src.auth.service.user import ...` | Deep path — tight coupling | `from src.auth import service as auth_service` |
| One `BaseSettings` for the whole app | Every domain reads every var | One `BaseSettings` per domain |
| Mocking the DB in integration tests | Mock/prod divergence fires in prod | Real DB + `dependency_overrides` for auth/external only |
| New domain `models.py` not imported in `migrations/env.py` | Autogenerate emits `DROP TABLE` for it | Add the `# noqa: F401` import |
| Secret with a default (`JWT_SECRET: str = "dev"`) | Ships a known secret to prod | No default — crash at startup instead |

## Automated coverage

`ruff` catches some of this — `ASYNC` rules flag blocking calls in async functions, `UP`
flags deprecated APIs:

```shell
.venv/bin/ruff check src tests
```

Ruff does **not** catch: the `response_model` double-build, DB mocking, missing
`migrations/env.py` imports, or secrets with defaults. Those need eyes.
