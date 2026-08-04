"""Runtime configuration for the three-agent SQL chat pipeline."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value else default


@dataclass(frozen=True)
class Settings:
    # Model per agent. Opus 5 everywhere by default; override per agent via env.
    guard_model: str = field(default_factory=lambda: _env("GUARD_MODEL", "claude-opus-5"))
    sql_model: str = field(default_factory=lambda: _env("SQL_MODEL", "claude-opus-5"))
    responder_model: str = field(default_factory=lambda: _env("RESPONDER_MODEL", "claude-opus-5"))

    # Effort controls thinking depth and overall token spend (low|medium|high|xhigh|max).
    guard_effort: str = field(default_factory=lambda: _env("GUARD_EFFORT", "low"))
    sql_effort: str = field(default_factory=lambda: _env("SQL_EFFORT", "medium"))
    responder_effort: str = field(default_factory=lambda: _env("RESPONDER_EFFORT", "low"))

    # Database
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", ""))
    statement_timeout_ms: int = field(
        default_factory=lambda: int(_env("STATEMENT_TIMEOUT_MS", "5000"))
    )

    # Hard cap injected into every generated query.
    max_rows: int = field(default_factory=lambda: int(_env("MAX_ROWS", "200")))


settings = Settings()
