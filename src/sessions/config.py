"""Session lifetime. Env prefix: SESSION_"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class SessionConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SESSION_", env_file=".env", extra="ignore")

    TTL_S: int = 8 * 3600
    COOKIE_NAME: str = "sd_session"


session_settings = SessionConfig()
