"""Attach a session to every request and refresh its cookie on every response.

This is middleware rather than a dependency for one reason: when a handler
returns its own `Response` (a redirect, a rendered template), FastAPI discards
the headers set on an injected `Response`. Cookies set from a dependency would
survive on JSON endpoints and silently vanish on every page — which strands the
user in a fresh session after each redirect.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from src.sessions.config import session_settings
from src.sessions.service import store


class SessionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        session_id, entry = store.load(request.cookies.get(session_settings.COOKIE_NAME))
        request.state.session_id = session_id
        request.state.session = entry

        response = await call_next(request)

        response.set_cookie(
            session_settings.COOKIE_NAME,
            session_id,
            httponly=True,
            samesite="lax",
            max_age=session_settings.TTL_S,
        )
        return response
