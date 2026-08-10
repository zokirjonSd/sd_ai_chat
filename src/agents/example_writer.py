"""Draft worked examples for a freshly connected database.

**Not part of the chat request path**, and not called automatically: a database
ships with no examples, and this offers a first draft of `data/examples.md` to
seed the file rather than starting from a blank page. What it returns is meant
to be *read and corrected by a person* before it is saved -- the model is
guessing join paths from names, which is exactly the guess the examples exist to
replace.

Every generated query goes through `sql_guard.validate()` (`examples.keep_valid`)
before it is kept, because an example lives in a prompt: a bad one would teach
the model the wrong thing on every later request. Retrieval and the file format
live in `src/datasource/examples.py`.
"""

from __future__ import annotations

import logging

from src import providers
from src.agents import base, prompts
from src.datasource import examples
from src.sessions.models import ChatContext

log = logging.getLogger(__name__)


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

    return examples.format_examples(examples.keep_valid(examples.parse_pairs(raw)))
