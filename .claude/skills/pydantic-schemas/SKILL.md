---
name: pydantic-schemas
description: Pydantic v2 conventions — validators and Field constraints, the shared CustomModel base, field_serializer instead of json_encoders, and per-domain BaseSettings. Use when writing or editing schemas.py, adding request/response models, adding a setting or env var, or customizing serialization.
---

# Pydantic v2 schemas

Pydantic v2 only. `json_encoders`, `.dict()`, and other v1 APIs are removed — if you're
reaching for one, you're following a stale example.

## Push validation into the type

Let Pydantic do the work; don't hand-roll checks in the route.

```python
from enum import StrEnum
from pydantic import AnyUrl, EmailStr, Field

from src.models import CustomModel


class Channel(StrEnum):
    EMAIL = "EMAIL"
    PUSH = "PUSH"


class ReminderCreate(CustomModel):
    title: str = Field(min_length=1, max_length=128)
    slug: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    email: EmailStr
    lead_minutes: int = Field(ge=0)          # required, must be >= 0
    channel: Channel | None = None
    callback_url: AnyUrl | None = None
```

**Never** `Field(ge=0, default=None)` — the constraint and the default contradict each other.
Pick one:
- required: `Field(ge=0)`
- optional: `int | None = Field(default=None, ge=0)`

## Inherit from CustomModel

Every schema extends `src.models.CustomModel` (`src/models.py`), which sets
`populate_by_name=True`, `from_attributes=True`, and a `@field_serializer` that renders
datetimes as tz-aware ISO-8601. Inheriting is what keeps datetime output consistent across
the whole API.

For per-field serialization use `@field_serializer`, or annotate the type with
`PlainSerializer`. Not `model_config = ConfigDict(json_encoders={...})` — deprecated.

## Settings: one BaseSettings per domain

Global settings (`ENVIRONMENT`, `DATABASE_URL`) live in `src/config.py`. Everything else
belongs to a domain, with an env prefix:

```python
# src/auth/config.py
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTH_", env_file=".env", extra="ignore")

    JWT_ALG: str = "HS256"
    JWT_SECRET: str            # no default — fails loudly if unset
    JWT_EXP_MINUTES: int = 5


auth_settings = AuthConfig()
```

One god-settings object for the whole app means every domain reads every var and nobody can
tell what's actually used. Secrets get **no default** — a missing secret should crash at
startup, not silently run with `"change-me"`.

Add every new var to `.env.example` too.

## ValueError becomes a 422

Raising `ValueError` inside a Pydantic validator surfaces as a clean `422` with field
detail. You don't need to catch it in the route.

Full rationale: `docs/fastapi-best-practices.md` (Pydantic).
