"""System prompts, loaded from the .md files beside this module.

Edit the Markdown, not the Python. Each file is read once and cached, so the
bytes stay identical across requests -- these strings sit in the prompt-cached
prefix, and any variation re-bills the whole prompt.

The SQL prompt uses %%NAME%% placeholders rather than str.format() braces so that
a literal `{` or `}` in a schema or example can never break substitution.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

_DIR = Path(__file__).parent


@cache
def load(name: str) -> str:
    """Read a prompt file. Cached: the same bytes on every request."""
    return (_DIR / f"{name}.md").read_text(encoding="utf-8").rstrip()


def render(template: str, **values: str) -> str:
    """Substitute %%NAME%% placeholders. Raises if any placeholder is left unfilled."""
    out = template
    for key, value in values.items():
        out = out.replace(f"%%{key.upper()}%%", value)
    if "%%" in out:
        leftover = out[out.index("%%") : out.index("%%") + 40]
        raise ValueError(f"unfilled placeholder in prompt near: {leftover!r}")
    return out


GUARD = load("guard")
RESPONDER = load("responder")
SQL_WRITER = load("sql_writer")
TABLE_ROUTER = load("table_router")
SCHEMA_DESCRIBER = load("schema_describer")  # once per schema, not per question
EXAMPLE_WRITER = load("example_writer")  # setup-time only, not in the chat path


def responder_user_turn(
    user_question: str, raw_data: str, coverage: str = "", table_note: str = ""
) -> str:
    """The volatile half of the responder request -- kept out of the cached prefix."""
    note = f"\nCoverage: {coverage}" if coverage else ""
    table = f"\nTable: {table_note}" if table_note else ""
    return f"User's Question: {user_question}\nRaw System Data: {raw_data}{note}{table}"
