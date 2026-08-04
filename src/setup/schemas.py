"""Setup API shapes."""

from __future__ import annotations

from src.models import CustomModel


class ModelOption(CustomModel):
    id: str
    label: str
    recommended: bool


class ModelListResponse(CustomModel):
    """What POST /api/models returns: the models this key can actually use."""

    models: list[ModelOption]
