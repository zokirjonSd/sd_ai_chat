# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
source .venv/bin/activate                          # or use .venv/bin/python directly
pip install -r requirements.txt

python -m unittest test_sql_guard -v               # offline: no API key, no database
python -m unittest test_sql_guard.TestRejects.test_stacked_statement   # single test
python smoke_test.py                               # live agents 1+2, fake rows for 3; needs ANTHROPIC_API_KEY, no DB

python main.py                                     # interactive REPL
python main.py --debug "show me the latest sales"  # prints the guard verdict and generated SQL to stderr
```

There is no linter or formatter configured.

## Architecture

A three-stage text-to-SQL pipeline (`pipeline.ask()` is the single entry point).
Each stage sees the minimum it needs, and stages do not trust each other:

| Stage | Sees | Does not see |
|---|---|---|
| `agents/guard.py` | raw user text | schema, SQL |
| `agents/sql_writer.py` | guard's cleaned `clean_query` + schema | raw user text |
| `agents/responder.py` | result rows + original question | SQL, schema |

`agents/sql_writer.py` is deliberately fed `verdict.clean_query`, **not** the raw
user input — that is what strips injected instructions before they reach the
agent holding the schema. Preserve this when editing `pipeline.py`.

### Trust model

The firewall agent is a filter, not a security boundary; a model can be talked
out of its instructions. The enforcement lives in two model-free layers:

- **`sql_guard.validate()`** — the real gate. Single statement, `SELECT`/`WITH`
  only, no write/DDL keywords, no `information_schema` or `pg_*`, `LIMIT` capped
  at `settings.max_rows`.
- **`db.py`** — `default_transaction_read_only=on` + statement timeout. The
  `DATABASE_URL` role is expected to hold `SELECT` and nothing else.

Two rules that are enforced in code rather than in prompt text, because prompt
instructions are best-effort:
- `responder.strip_identifiers()` drops `id` / `*_id` columns **before** the
  model sees a row.
- Validator rejection reasons are logged but never returned to the user — they
  describe the schema and the filter. `pipeline.ask()` substitutes a generic
  message. Keep it that way.

### The mask invariant in `sql_guard.py`

`mask()` returns a **same-length** copy of the query with string literals and
comments blanked out. Every check runs against the mask; every edit applies to
the original at offsets found in the mask. This is what lets the validator be
strict about keywords without corrupting a query like
`WHERE name = 'drop table demo'`, and what stops a `;` inside a literal from
reading as a stacked statement.

If you touch `mask()`, the length assertion at its end must keep holding —
breaking it silently corrupts generated SQL rather than raising.
Double-quoted identifiers are left *visible* on purpose so `"pg_tables"` cannot
slip past the pattern checks.

`guard.analyze()` fails closed: any exception, unparseable reply, or empty
`clean_query` returns BLOCKED.

## Claude API usage

All calls go through `agents/base.call()`. Model is `claude-opus-5` by default
(per-agent override via env, see `config.py`).

- `temperature`, `top_p`, `top_k`, and `budget_tokens` return 400 on Opus 5 —
  do not add them. Depth is controlled by `output_config.effort`.
- Thinking is on by default on Opus 5; `max_tokens` caps thinking *plus* text.
- `base.call()` checks `stop_reason == "refusal"` before reading `content` and
  raises `AgentRefusal`. Callers translate that into a safe user-facing message.
- `anthropic` is imported lazily inside `base.client()` so the test suite and
  plain imports work with no SDK and no credentials present. Do not hoist it.

### Prompts and caching

The three system prompts live in `prompts/*.md`; `prompts/__init__.py` is only a
cached loader. **Edit the Markdown, not the Python.** Substitution uses
`%%NAME%%` placeholders and `prompts.render()`, not `str.format()`, so a literal
`{` or `}` in a schema or example cannot break it; `render()` raises if any
placeholder is left unfilled.

Prompts are marked `cache_control` via `base.cached_system()` and must stay
**byte-stable** across requests. Anything volatile (the user's question, the
result rows) belongs in the user turn — see `prompts.build_user_turn()`.
Interpolating a timestamp, session ID, or per-request value into a system prompt
invalidates the whole cached prefix.

`schema.py` feeds the SQL agent's cached prefix, so schema edits are a cache
reset; that is expected and fine, but don't make the schema string vary per
request.

## Layout note

Modules live at the project root and `agents/` imports them absolutely
(`import sql_guard`, `from config import settings`). Commands must therefore be
run from the project root.

`agents/README.md` documents each agent's contract, failure mode, and how to add
a fourth one.

## Subagents

`.claude/agents/` holds two dev-time helpers for this repo (they are not part of
the running app): `sql-guard-auditor` attacks `sql_guard.validate()` and files
bypasses as failing tests — run it after any edit to `mask()`; `prompt-reviewer`
reviews `prompts/*.md` for injection resistance and cache safety.
