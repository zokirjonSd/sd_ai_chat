"""Global settings only. Anything a single domain owns lives in that domain's config."""

from __future__ import annotations

from enum import StrEnum

from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "LOCAL"
    STAGING = "STAGING"
    PRODUCTION = "PRODUCTION"


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: Environment = Environment.LOCAL

    # Who the assistant says it is. It introduces itself with this name.
    #
    # There is deliberately no list of topics here. The router picks tables per
    # question out of the whole database, so any list written up front is either
    # narrower than what the assistant can actually answer -- which turns into
    # telling people not to ask -- or so vague it says nothing.
    APP_NAME: str = "Data Assistant"


settings = Config()
