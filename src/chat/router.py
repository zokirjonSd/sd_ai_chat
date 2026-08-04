"""Chat endpoints.

Both handlers are `def`, not `async def`: each blocks on provider SDK calls and
a database round trip, and FastAPI runs sync handlers in a threadpool. Making
them `async def` would freeze the event loop for every other request.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.chat import service
from src.chat.schemas import ChatResponse
from src.config import settings as app_settings
from src.sessions.dependencies import CurrentSession, ReadySession, next_step
from src.templating import templates

router = APIRouter()


@router.get("/chat", response_class=HTMLResponse, include_in_schema=False)
def chat_page(request: Request, session: CurrentSession):
    if not session.ctx.ready:
        return RedirectResponse(next_step(session), status_code=303)
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            "step": 4,
            "ctx": session.ctx,
            # No list of example subjects: the router chooses tables per
            # question, so naming a few would only tell the user not to ask
            # about the rest.
            "greeting": (
                f"Salom! Men {app_settings.APP_NAME}. Ma'lumotlaringiz haqida "
                f"istalgan savolingizni bering."
            ),
        },
    )


@router.post(
    "/api/chat",
    response_model=ChatResponse,
    summary="Ask one question",
    description="Runs the message through the guard, the SQL agent, the database, "
    "and the answering agent. Returns 409 when setup is incomplete.",
)
def ask(session: ReadySession, message: Annotated[str, Form()]) -> ChatResponse:
    result = service.ask(session.ctx, message)
    return ChatResponse(**result.model_dump())


@router.post(
    "/api/chat/more",
    response_model=ChatResponse,
    summary="Continue the last answer",
    description="Re-runs the previous question's query at the next offset. Takes no "
    "input at all, so it cannot be a way to smuggle text past the firewall.",
)
def more(session: ReadySession) -> ChatResponse:
    result = service.next_page(session.ctx)
    return ChatResponse(**result.model_dump())
