---
name: fastapi-domain-structure
description: Where code goes in this project and how domains import from each other. Use when adding a new domain/feature package, creating router/service/schemas files, deciding which file a piece of logic belongs in, or writing a cross-domain import.
---

# Domain structure

Organize by **domain, not by file type**. One package per bounded context under `src/`.

```
src/
├── {domain}/           # auth/, reminders/, ...
│   ├── router.py       # API endpoints — no business logic
│   ├── schemas.py      # Pydantic models (inherit src.models.CustomModel)
│   ├── models.py       # SQLAlchemy ORM models (inherit src.database.Base)
│   ├── service.py      # Business logic — the only place that talks to the DB
│   ├── dependencies.py # Route dependencies (validate + load + return)
│   ├── config.py       # Domain BaseSettings, env_prefix="{DOMAIN}_"
│   ├── constants.py    # ErrorCode StrEnum and other constants
│   ├── exceptions.py   # Domain exceptions, subclassing src.exceptions
│   └── utils.py        # Helpers with no domain dependencies
├── config.py           # Global settings only (ENVIRONMENT, DATABASE_URL)
├── models.py           # CustomModel — shared Pydantic base
├── exceptions.py       # DetailedHTTPException + NotFound/BadRequest/...
├── database.py         # Base, metadata, engine, SessionFactory, get_db
├── constants.py        # Global ErrorCode
└── main.py             # FastAPI app, lifespan, include_router calls
```

Not every domain needs every file. Add files as the domain earns them — a domain with no
config doesn't get an empty `config.py`.

## Cross-domain imports

Always import **the module**, never the leaf. This keeps coupling at the package boundary
and survives refactors inside the other domain.

```python
# DO
from src.auth import constants as auth_constants
from src.auth import service as auth_service
from src.reminders.constants import ErrorCode as RemindersErrorCode

# DON'T
from src.auth import *                        # noqa — never
from src.auth.service.user import get_by_id   # deep path, tight coupling
```

## Layering rule

`router.py` → `service.py` → DB. A router should read as: take validated input from a
dependency, call one service function, return it. If a router contains a query or an
`if` chain about business rules, it belongs in `service.py`.

## Wiring a new domain

1. Create `src/{domain}/` with the files it needs.
2. Add `from src.{domain} import models as {domain}_models  # noqa: F401` to
   `migrations/env.py` — **autogenerate drops tables it cannot see**.
3. Include the router in `src/main.py` with a prefix and tag.

Full rationale: `docs/fastapi-best-practices.md` (Project Structure).
