"""Shared Pydantic base."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class CustomModel(BaseModel):
    """Base for every schema in the project."""

    model_config = ConfigDict(populate_by_name=True, from_attributes=True)
