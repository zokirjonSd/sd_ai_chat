# sd_ai_chat

Chat with a MySQL or MariaDB database in plain language. The database is
configured once on the server; each user brings their own AI key, held in memory
for the session and never written to disk.

```
Choose an AI  ──>  Chat
```

Every message runs through four agents before an answer comes back:

| | Agent | Job |
|---|---|---|
| 1 | `src/agents/guard.py` | Screens the question. Business data passes; schema questions, SQL requests, write commands, and prompt injection are blocked. Fails closed. |
| 2 | `src/agents/table_router.py` | Picks the tables the question needs, out of a compact catalog. A 319-table database is far too big to describe on every message. |
| 3 | `src/agents/sql_writer.py` | Turns the cleaned question into one read-only MySQL `SELECT`, seeing only those tables. |
| 4 | `src/agents/responder.py` | Answers from the returned rows alone. |

Works with Anthropic, OpenAI, or Gemini. Follow-up questions work — "and last
month?" resolves against what you asked before.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev,all]'

cp .env.example .env      # set DB_NAME and the rest of DB_*
uvicorn src.main:app --reload
```

Open <http://127.0.0.1:8000>, pick an AI, paste your key, and start asking. The
schema is read at startup — the log line tells you how many tables it found.

Only need one provider? `pip install -e '.[dev,anthropic]'`. A provider whose SDK
is absent is simply hidden from the picker.

## Tests

```bash
pytest                          # 142 tests
ruff check src tests
```

No API key, no database, and no network. `tests/conftest.py` fakes the provider
and the database; the pipeline, the SQL validator, and the session store all run
for real.

## Security

The firewall agent is a **filter, not a boundary** — a language model can be
talked out of its instructions, so it cannot be the only thing between a user and
your data. Three model-free layers do the real work:

1. **`src/datasource/sql_guard.py`** — deterministic validation of every generated
   query. One statement, `SELECT`/`WITH` only, no write or DDL keywords, no
   `information_schema` or `pg_*`, row cap enforced. Checks run against a
   length-preserving mask, so literals and comments can neither hide a stacked
   statement nor be corrupted on the way out.
2. **The connection** — `SET SESSION TRANSACTION READ ONLY` plus a statement
   timeout, applied before anything generated can run.
3. **The database account** — point `DB_USER` at one holding `SELECT` and
   nothing else. This is the layer that matters most and the only one this repo
   cannot do for you:

```sql
CREATE USER 'chat_ro'@'%' IDENTIFIED BY 'choose-a-password';
GRANT SELECT ON your_db.* TO 'chat_ro'@'%';
FLUSH PRIVILEGES;
```

Two further leaks are closed in code rather than by prompt text: ID columns are
dropped before the answering agent ever sees a row, and query rejection reasons
are logged but never shown — they would describe your schema.

## Layout

```
src/
  providers/     Anthropic, OpenAI, Gemini behind one interface
  agents/        the three agents, + prompts/*.md
  datasource/    the configured database: connection, introspection,
                 sql_guard, and the shared schema snapshot
  sessions/      per-user state, in-memory store, cookie middleware
  setup/         the AI step
  chat/          the pipeline and its endpoints
  main.py        FastAPI app
tests/
```

Architecture, conventions, and the trust model: [AGENTS.md](./AGENTS.md).
Configuration: [.env.example](./.env.example) — all optional.
