"""FastAPI app.

uvicorn src.main:app --reload
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from src.chat.router import router as chat_router
from src.config import Environment, settings
from src.datasource import schema_cache
from src.datasource.config import datasource_settings
from src.error_handlers import register_exception_handlers
from src.sessions.dependencies import CurrentSession, next_step
from src.sessions.middleware import SessionMiddleware
from src.sessions.service import store
from src.setup.router import router as setup_router
from src.templating import STATIC_DIR

SHOW_DOCS_IN = {Environment.LOCAL, Environment.STAGING}

DESCRIPTION = """
Ask questions about your own MySQL or MariaDB database in plain language.

Three agents stand between the question and the data:

1. **Guard** — screens the question. Business data passes; schema questions,
   SQL requests, write commands, and prompt injection are blocked. Fails closed.
2. **SQL writer** — turns the cleaned question into a single read-only `SELECT`,
   which is then checked by a deterministic validator with no model in the loop.
3. **Responder** — answers from the returned rows alone, with identifiers
   stripped before it ever sees them.

Bring your own API key -- it is held in memory for the session only and never
written to disk. The database is configured on the server; nobody is asked for
a connection string.
"""

# uvicorn configures its own loggers and leaves the root alone, so without this
# every log.info in the app is silently dropped -- including the line that says
# which tables a question routed to, which is the first thing to read when an
# answer comes back wrong.
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)-8s %(name)s: %(message)s",
    force=True,
)
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Read the schema once, at boot.

    Deliberately does not crash on failure. A wrong password should be obvious
    from the log within a second of starting; a database that is briefly down
    should not put the process into a crash loop. Either way `schema_cache`
    retries on the first request that needs it.
    """
    if not datasource_settings.configured:
        log.error("DB_NAME is not set -- the chat has no database to read. See .env.example")
    else:
        try:
            snapshot = schema_cache.refresh()
            log.info(
                "connected to %s@%s:%s/%s -- %d tables",
                datasource_settings.USER,
                datasource_settings.HOST,
                datasource_settings.PORT,
                datasource_settings.NAME,
                snapshot.table_count,
            )
        except Exception as exc:  # noqa: BLE001 - reported, not fatal
            log.error("could not read the schema at startup: %s", exc)
    yield


app_kwargs: dict = {
    "title": "Data Chat",
    "version": "0.1.0",
    "description": DESCRIPTION,
    "lifespan": lifespan,
}
if settings.ENVIRONMENT not in SHOW_DOCS_IN:
    app_kwargs["openapi_url"] = None  # disables /docs and /redoc

app = FastAPI(**app_kwargs)
app.add_middleware(SessionMiddleware)
register_exception_handlers(app)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(setup_router, tags=["setup"])
app.include_router(chat_router, tags=["chat"])


@app.get("/", include_in_schema=False)
def index(session: CurrentSession) -> RedirectResponse:
    return RedirectResponse(next_step(session), status_code=303)


@app.post("/reset", include_in_schema=False)
def reset(request: Request) -> RedirectResponse:
    # Drop the entry and let the cookie point at nothing. The middleware mints a
    # fresh empty session on the next request, which is what "start over" means.
    store.drop(request.state.session_id)
    return RedirectResponse("/setup/ai", status_code=303)


@app.get("/healthcheck", include_in_schema=False)
def healthcheck() -> dict[str, object]:
    return {
        "status": "ok",
        "sessions": store.count(),
        "schema_ready": schema_cache.ready(),
        "tables": schema_cache.current().table_count,
    }
