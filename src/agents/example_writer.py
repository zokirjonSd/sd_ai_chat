"""Setup-time helper: invent few-shot examples for a freshly connected database.

**Not part of the chat request path.** This runs once, on the schema setup step,
and its output is baked into Agent 2's system prompt. It exists because few-shot
examples teach join paths better than DDL does, and a user's own database ships
with none.

Every generated query is run through `sql_guard.validate()` before being kept.
The examples end up inside Agent 2's prompt, so a bad one would be teaching the
model the wrong thing on every later request.
"""

from __future__ import annotations

import logging
import re

from src import providers
from src.agents import base, prompts
from src.datasource import sql_guard
from src.datasource.config import datasource_settings
from src.sessions.models import ChatContext

log = logging.getLogger(__name__)

_PAIR_RE = re.compile(r"^Q:\s*(?P<q>.+?)\n\s*A:\s*(?P<a>.+?)(?=\n\s*Q:|\Z)", re.S | re.M)


def parse_pairs(text: str) -> list[tuple[str, str]]:
    """Pull Q/A pairs out of the model's reply."""
    pairs = []
    for match in _PAIR_RE.finditer(text.strip()):
        question = " ".join(match.group("q").split())
        answer = sql_guard.strip_fences(match.group("a").strip())
        if question and answer:
            pairs.append((question, answer))
    return pairs


def keep_valid(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Discard any example whose SQL would not survive the real validator."""
    kept = []
    for question, sql in pairs:
        try:
            safe = sql_guard.validate(sql, max_rows=datasource_settings.MAX_ROWS)
        except sql_guard.UnsafeSQLError as exc:
            log.info("discarded generated example %r: %s", question, exc)
            continue
        kept.append((question, safe.sql))
    return kept


def format_examples(pairs: list[tuple[str, str]]) -> str:
    return "\n\n".join(f"Q: {q}\nA: {sql}" for q, sql in pairs)


def generate(ctx: ChatContext, schema_text: str) -> str:
    """Return an examples block, or an empty string if generation fails.

    Failure is not fatal: the pipeline works without examples, just less well.
    """
    try:
        raw = base.call(
            ctx,
            system=prompts.EXAMPLE_WRITER,
            user=schema_text,
            max_tokens=4096,
            effort="medium",
        )
    except providers.ProviderError:
        log.exception("example generation failed")
        return ""

    return format_examples(keep_valid(parse_pairs(raw)))
