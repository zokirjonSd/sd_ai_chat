---
name: fastapi-routes
description: Writing FastAPI endpoints — async vs sync choice, Annotated dependencies, REST conventions, response_model, OpenAPI docs, and BackgroundTasks vs a task queue. Use when adding or editing anything in a router.py, choosing between async def and def, or wiring dependencies into a route.
---

# Routes

## async def or def — decide with this table

| Route does this                       | Use                                              |
|---------------------------------------|--------------------------------------------------|
| `await`-able non-blocking I/O         | `async def`                                       |
| Blocking I/O (no async client exists) | `def` — FastAPI runs it in a threadpool           |
| Mix of both                           | `async def` + `run_in_threadpool` for the blocking part |
| CPU-bound work (>50 ms)               | Offload to a worker process                       |

The failure mode: **any blocking call inside `async def` freezes the whole event loop** —
not just that request, every request on the worker.

```python
# DON'T
@router.get("/bad")
async def bad():
    time.sleep(10)                  # blocks every request on this worker
    requests.get(url)               # same — requests is sync

# DO — sync route, threadpool
@router.get("/ok")
def ok():
    time.sleep(10)                  # blocks one threadpool worker only

# DO — async route calling a sync library
from fastapi.concurrency import run_in_threadpool

@router.get("/wrap")
async def wrap():
    return await run_in_threadpool(legacy_sync_client.fetch, "id")
```

Threadpool caveat: Starlette's default is 40 threads. Don't pick sync routes "just because" —
saturating the pool slows every sync route.

## Dependencies — use `Annotated`

```python
from typing import Annotated
from fastapi import Depends

ReminderDep = Annotated[dict, Depends(valid_reminder_id)]

@router.get("/reminders/{reminder_id}")
async def get_reminder(reminder: ReminderDep):
    return reminder
```

Not `reminder: dict = Depends(valid_reminder_id)` — legacy form, gotchas with defaults.

**Dependencies validate, they don't just inject.** Load the row, raise if missing, return it:

```python
async def valid_reminder_id(reminder_id: UUID4) -> dict:
    reminder = await service.get_by_id(reminder_id)
    if not reminder:
        raise ReminderNotFound()
    return reminder
```

**Chain them** for reuse — ownership checks compose on top of existence checks:

```python
async def valid_owned_reminder(
    reminder: Annotated[dict, Depends(valid_reminder_id)],
    token_data: Annotated[dict, Depends(parse_jwt_data)],
) -> dict:
    if reminder["creator_id"] != token_data["user_id"]:
        raise UserNotOwner()
    return reminder
```

Rules:
- Deps are **cached per request** — the same `Depends(x)` in 5 places runs once.
- Prefer `async def` deps. Sync deps burn a threadpool slot for a trivial check.
- Use the **same path-variable name** across endpoints that share a dependency.

## Document every endpoint

```python
@router.post(
    "/reminders",
    response_model=ReminderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a reminder",
    description="Creates a reminder owned by the authenticated user.",
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse, "description": "Validation error"},
    },
)
async def create_reminder(payload: ReminderCreate) -> ReminderResponse: ...
```

Don't both return a Pydantic model **and** set `response_model=` to the same class — the
model gets built twice. Return a dict/ORM row and let `response_model` validate, or drop
`response_model` and trust the return annotation.

## Errors

Never wrap a route body in `except Exception` — it hides bugs and turns 500s into silent
200s. Catch the specific class and raise the domain exception from `src/{domain}/exceptions.py`.

## BackgroundTasks vs a task queue

| BackgroundTasks                   | Celery / Arq / RQ                       |
|-----------------------------------|-----------------------------------------|
| < 1 second                        | Seconds to minutes                      |
| Failure can be silently dropped   | Needs retries / visibility              |
| In-process (log a row)            | CPU-heavy or separate pool              |
| No scheduling                     | Needs cron, ETA, rate limiting          |

BackgroundTasks run after the response, **in the same worker**. Worker dies → task lost,
no retry. Don't use them for anything you'd page on.

Full rationale: `docs/fastapi-best-practices.md` (Async Routes, Dependencies, Miscellaneous).
