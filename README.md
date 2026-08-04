# sd_ai_chat

Three-agent pipeline that answers business questions from a PostgreSQL database
in natural language.

```
user text
   │
   ├─▶ Agent 1  agents/guard.py       firewall + intent analysis  → SAFE | BLOCKED
   │                                   (fails closed: any error = BLOCKED)
   ├─▶ Agent 2  agents/sql_writer.py  clean question → PostgreSQL SELECT
   │       └─▶  sql_guard.py          deterministic validator (no model involved)
   │       └─▶  db.py                 read-only connection + statement timeout
   │
   └─▶ Agent 3  agents/responder.py   rows → natural answer (IDs stripped first)
```

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in ANTHROPIC_API_KEY and DATABASE_URL
```

Put your real schema in `schema.py` (or point `SCHEMA_FILE` at a `.sql` dump).
The few-shot examples matter more than the DDL — they teach the join paths.

## Run

```bash
python main.py                              # interactive
python main.py "show me the latest sales"
python main.py --debug "..."                # also prints the verdict and the SQL

python -m unittest test_sql_guard -v        # offline; no key, no database
python smoke_test.py                        # live agents; needs a key, no database
```

## Security model

The firewall agent is a **filter, not a boundary** — a language model can be
talked out of its instructions, so it cannot be the thing standing between a
user and your data. Three independent layers do the real work, and each one
holds if the others fail:

1. **`agents/guard.py`** — intent classification. Structured output, so a
   malformed reply can't be mistaken for a verdict. Fails closed.
2. **`sql_guard.py`** — deterministic validation of the generated SQL, with no
   model in the loop. Single statement only, must start with `SELECT`/`WITH`,
   no write or DDL keywords, no `information_schema` / `pg_*`, row cap enforced.
   Checks run against a length-preserving mask of the query, so literals and
   comments can't hide a stacked statement and can't be corrupted on the way out.
3. **`db.py`** — `default_transaction_read_only=on` plus a statement timeout.
   **Point `DATABASE_URL` at a role that has `SELECT` and nothing else.** That
   grant is the only layer an attacker cannot argue with.

Layer 3 is the one that matters most and the one this repo cannot do for you.

Two further leaks are closed deterministically rather than by prompt text:
`agents/responder.py` drops `id` / `*_id` columns before the model ever sees a
row, and rejection reasons are logged but never returned to the user (they would
describe the schema and the filter).

## Prompts

The three system prompts are Markdown, in `prompts/`:

```
prompts/guard.md         Agent 1 — firewall
prompts/sql_writer.md    Agent 2 — SQL generation  (%%MAX_ROWS%%, %%SCHEMA_AND_EXAMPLES%%)
prompts/responder.md     Agent 3 — natural answer
```

Edit these directly; `prompts/__init__.py` just loads and caches them. They are
prompt-cached, so keep them byte-stable and leave per-request values out.

`agents/README.md` documents each agent's contract and failure mode.

## Configuration

Everything is env-driven, see `.env.example` — per-agent model and effort,
`MAX_ROWS`, `STATEMENT_TIMEOUT_MS`, `SCHEMA_FILE`.

## Subagents (development only)

`.claude/agents/` holds two Claude Code helpers for working on this repo. They
are not part of the running app:

- **`sql-guard-auditor`** — tries to break `sql_guard.validate()` and files any
  bypass as a failing test. Run it after touching `mask()`.
- **`prompt-reviewer`** — reviews `prompts/*.md` for injection resistance,
  leakage, and cache safety.
