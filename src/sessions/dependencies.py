"""Session dependencies.

The session itself is attached by `SessionMiddleware`; these just read it.
`CurrentSession` hands it to a handler, `ReadySession` additionally refuses when
setup is incomplete -- the API equivalent of the redirect the pages perform.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from src.constants import ErrorCode
from src.exceptions import Conflict
from src.sessions.service import Entry


class SetupIncomplete(Conflict):
    CODE = ErrorCode.SETUP_INCOMPLETE
    MESSAGE = "Choose an AI first"


def next_step(entry: Entry) -> str:
    """Where this session belongs: the AI step, or the chat."""
    return "/chat" if entry.ctx.ai_ready else "/setup/ai"


async def current_session(request: Request) -> Entry:
    return request.state.session


CurrentSession = Annotated[Entry, Depends(current_session)]


async def ready_session(entry: CurrentSession) -> Entry:
    if not entry.ctx.ready:
        raise SetupIncomplete
    return entry


ReadySession = Annotated[Entry, Depends(ready_session)]
