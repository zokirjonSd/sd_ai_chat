"""Setup: choose an AI.

That is the whole of it. The database is server configuration, so there is no
step where someone is asked for a host and a password -- they would not know it,
and everyone using the chat is asking about the same database anyway.

Handlers are `def` on purpose -- the POST blocks on provider calls, and FastAPI
runs sync handlers in a threadpool.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src import providers
from src.sessions.dependencies import CurrentSession
from src.setup import service
from src.setup.schemas import ModelListResponse, ModelOption
from src.templating import templates

router = APIRouter()


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# --------------------------------------------------------------------------- #
# Step 1 -- choose an AI


@router.get("/setup/ai", response_class=HTMLResponse, include_in_schema=False)
def ai_page(request: Request, session: CurrentSession):
    return templates.TemplateResponse(
        request,
        "setup_ai.html",
        {"step": 1, "providers": providers.available(), "ctx": session.ctx},
    )


@router.post(
    "/api/models",
    response_model=ModelListResponse,
    summary="List the models an API key can use",
    description="Doubles as key validation: a rejected key returns 400.",
)
def list_models(
    provider: Annotated[str, Form()],
    api_key: Annotated[str, Form()],
) -> ModelListResponse:
    models = providers.get(provider).list_models(api_key.strip())
    return ModelListResponse(
        models=[ModelOption(id=m.id, label=m.label, recommended=m.recommended) for m in models]
    )


@router.post("/setup/ai", response_class=HTMLResponse, include_in_schema=False)
def ai_submit(
    request: Request,
    session: CurrentSession,
    provider: Annotated[str, Form()],
    api_key: Annotated[str, Form()],
    model: Annotated[str, Form()],
):
    def render(message: str, probes=None):
        return templates.TemplateResponse(
            request,
            "setup_ai.html",
            {
                "step": 1,
                "providers": providers.available(),
                "ctx": session.ctx,
                "error": message,
                "probes": probes,
                "chosen": {"provider": provider, "model": model},
            },
        )

    try:
        report = service.verify_ai(provider, api_key, model)
    except (providers.ProviderAuthError, providers.ProviderRateLimited) as exc:
        # Say what actually happened. Falling through to the probe-failed
        # message below would blame the model for a quota problem.
        return render(exc.message)
    except providers.ProviderError as exc:
        return render(f"Could not reach the provider: {exc.message}")

    if not report.ok:
        return render(
            "This model cannot drive the security filter reliably. "
            "Pick a different model — a stronger one usually fixes this.",
            probes=report.outcomes,
        )

    service.store_ai(session, provider, api_key, model)
    return _redirect("/chat")
