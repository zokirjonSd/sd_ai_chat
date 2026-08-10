"""Write one line of plain words for each table, once per schema.

Not part of the per-question path. It runs when `datasource/descriptions.py`
finds no file for the current schema, and what it writes is cached to disk --
so the cost is one model call per schema change, not per question.

Why it exists: the schema is English and the questions are Uzbek, so `d0_order`
and "savdo" share nothing a retriever can use. `TABLE_COMMENT` is the proper
home for those words, but writing comments onto a live production database is a
large ask for an app that otherwise only reads. This produces the same words
beside the database instead.

What it returns is a *draft*, and the file it lands in is meant to be edited: a
model reading `d0_bonus` and `d0_agent_paket` can confuse them exactly as the
router can. `descriptions.save` keeps hand-written lines, so a correction made
once survives the next regeneration.
"""

from __future__ import annotations

import logging

from src import providers
from src.agents import base, prompts
from src.agents.config import agents_settings
from src.datasource import descriptions
from src.datasource.constants import DESCRIPTION_LINE_RE
from src.sessions.models import ChatContext

log = logging.getLogger(__name__)

# Schemas already attempted in this process. Without it a schema the model
# cannot usefully describe -- or a provider that is down -- is retried on every
# single question, which turns a once-per-schema cost into a permanent one.
# Held in memory only: a restart is allowed to try again.
_attempted: set[str] = set()


def parse(raw: str, known: set[str]) -> dict[str, str]:
    """`name: words` lines, keeping only tables that exist.

    A name the model invented is dropped rather than stored: it would sit in the
    file forever, matching questions and describing nothing.
    """
    found = {}
    for match in DESCRIPTION_LINE_RE.finditer(raw or ""):
        name = match.group("table").lower()
        words = " ".join(match.group("words").split())[: agents_settings.DESCRIPTION_MAX_CHARS]
        if name in known and words:
            found[name] = words
    return found


def describe(ctx: ChatContext, snapshot) -> dict[str, str]:
    """Ask for a line per table. Returns {} on any failure -- never raises.

    Failing here costs accuracy, not the answer: routing carries on exactly as
    it did before, with an English catalog and an LLM to read it.
    """
    known = {t.name.lower() for t in snapshot.tables}
    try:
        raw = base.call(
            ctx,
            system=prompts.render(
                prompts.SCHEMA_DESCRIBER, language=agents_settings.DESCRIPTION_LANGUAGE
            ),
            user=snapshot.catalog_text,
            max_tokens=8192,
            effort=agents_settings.ROUTER_EFFORT,
        )
    except providers.ProviderError as exc:
        log.info("could not describe the schema: %s", exc)
        return {}
    return parse(raw, known)


def ensure(ctx: ChatContext, snapshot) -> bool:
    """Describe this schema if it has not been described yet.

    True when a new file was written, which is the caller's signal to drop the
    snapshot so the next one is built with the descriptions in its catalog.
    """
    if not agents_settings.DESCRIBE_SCHEMA or not snapshot.tables:
        return False
    fingerprint = descriptions.schema_hash(snapshot.tables)
    if fingerprint in _attempted or descriptions.is_current(snapshot.tables):
        return False

    _attempted.add(fingerprint)
    log.info("describing %d table(s) -- once for this schema", snapshot.table_count)
    found = describe(ctx, snapshot)
    if not found:
        return False
    descriptions.save(found, snapshot.tables)
    return True


def forget() -> None:
    """Allow this process to try again. For tests, and an explicit re-describe."""
    _attempted.clear()
