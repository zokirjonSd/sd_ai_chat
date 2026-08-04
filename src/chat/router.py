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
from src.chat.schemas import ChatResponse, ConversationInfo, ConversationView, Message
from src.config import settings as app_settings
from src.sessions.dependencies import CurrentSession, ReadySession, next_step
from src.templating import templates

router = APIRouter()


@router.get("/chat", response_class=HTMLResponse, include_in_schema=False)
def chat_page(request: Request, session: CurrentSession):
    if not session.ctx.ready:
        return RedirectResponse(next_step(session), status_code=303)
    view = _view(session.ctx)
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            "step": 4,
            "ctx": session.ctx,
            "view": view.model_dump(),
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
    return ChatResponse(**result.model_dump(), conversations=_threads(session.ctx))


@router.post(
    "/api/chat/more",
    response_model=ChatResponse,
    summary="Continue the last answer",
    description="Re-runs the previous question's query at the next offset. Takes no "
    "input at all, so it cannot be a way to smuggle text past the firewall.",
)
def more(session: ReadySession) -> ChatResponse:
    result = service.next_page(session.ctx)
    return ChatResponse(**result.model_dump(), conversations=_threads(session.ctx))


def _threads(ctx) -> list[ConversationInfo]:
    """The sidebar. Newest first: the thread someone wants is nearly always one
    they just had."""
    return [
        ConversationInfo(id=c.id, title=c.title or "New chat", active=c.id == ctx.active_id)
        for c in reversed(ctx.conversations)
    ]


def _view(ctx) -> ConversationView:
    """The sidebar plus the open thread, as the browser needs them."""
    conversations = _threads(ctx)
    messages: list[Message] = []
    for turn in ctx.turns:
        # `display` is what they typed; `question` is the cleaned form and only
        # a fallback for turns recorded before this existed.
        messages.append(Message(role="user", text=turn.display or turn.question))
        if turn.answer:
            messages.append(Message(role="bot", text=turn.answer))
    return ConversationView(conversations=conversations, messages=messages)


@router.post(
    "/api/chat/new",
    response_model=ConversationView,
    summary="Start a new conversation",
    description="Context is what makes a follow-up work, and the same thing makes an "
    "unrelated question inherit the wrong subject. This is how a user says "
    "'forget that'.",
)
def new_conversation(session: ReadySession) -> ConversationView:
    session.ctx.start_conversation()
    return _view(session.ctx)


@router.post(
    "/api/chat/open",
    response_model=ConversationView,
    summary="Reopen an earlier conversation",
)
def open_conversation(
    session: ReadySession, conversation_id: Annotated[str, Form()]
) -> ConversationView:
    # An unknown id leaves the current thread open rather than erroring: the
    # only way to reach one is a stale tab, and losing the sidebar over it would
    # be a worse outcome than ignoring the click.
    session.ctx.open_conversation(conversation_id)
    return _view(session.ctx)
