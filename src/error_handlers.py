"""Render AppError as JSON for API calls and as a page for browser navigations."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from src.constants import ErrorCode
from src.exceptions import AppError

log = logging.getLogger(__name__)


def _wants_json(request: Request) -> bool:
    return request.url.path.startswith("/api/") or "application/json" in request.headers.get(
        "accept", ""
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse | RedirectResponse:
        if _wants_json(request):
            return JSONResponse(
                {"error": {"code": exc.CODE, "message": exc.message}},
                status_code=exc.STATUS_CODE,
            )
        # A browser hitting a broken page is better served by the setup flow than
        # by a JSON blob it cannot read.
        log.info("%s on %s: %s", type(exc).__name__, request.url.path, exc.message)
        return RedirectResponse("/", status_code=303)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # Log the real cause, return a generic one: internal messages can name
        # tables, columns, and DSNs.
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse(
            {"error": {"code": ErrorCode.SERVER_ERROR, "message": "Something went wrong"}},
            status_code=500,
        )
