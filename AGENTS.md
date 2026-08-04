# AGENTS.md

Guidance for AI agents working in the `sd_ai_chat` backend.

## What this is

A web app that lets someone chat with **their own** MySQL or MariaDB database in
plain language.
They bring their own AI key, held in memory for the session and never written to disk.
The **database is server configuration** (`DB_*` in `.env`) — nobody is asked for a
connection string, because everyone is asking about the same database and the person at
the keyboard does not know its password.

One setup step, then the chat runs a five-step pipeline per message:

```
/setup/ai ──> ChatContext ──> /chat
                    │
   src/chat/service.py: ask(ctx, text)
                    │
     1. agents/guard.py         raw text     -> Verdict(SAFE|BLOCKED)
     2. agents/table_router.py  clean_query  -> the tables this question needs
     3. agents/sql_writer.py    + their DDL  -> SafeQuery
            └─ datasource/sql_guard.validate()   the actual gate
     4. datasource/service.run_select()      read-only connection
     5. agents/responder.py     rows         -> user-facing text
```

## Commands

```bash
source .venv/bin/activate
pip install -e '.[dev,all]'          # 'all' = every AI provider SDK

uvicorn src.main:app --reload        # http://127.0.0.1:8000

pytest                               # 142 tests, all offline
pytest tests/test_chat.py -v         # one module
pytest -k mask_preserves_length      # one behaviour

ruff check src tests
ruff format src tests
```

The suite needs **no API key, no database, and no network**. `tests/conftest.py` fakes the
provider and the database; everything else — `sql_guard`, the session store, prompt
assembly, the pipeline wiring — runs for real. Keep it that way: a suite that skips when a
dependency is missing is a suite that stops catching regressions.

## Domains

Organised by domain, not by file type. One package per bounded context under `src/`.

| Domain | What it owns |
|---|---|
| `providers/` | Anthropic, OpenAI, Gemini behind one interface. No router — a library domain. |
| `agents/` | The three pipeline agents + the setup-time `example_writer`. Prompts in `agents/prompts/*.md`. |
| `datasource/` | The configured MySQL database: connection, introspection, `sql_guard`, and the app-wide schema snapshot. |
| `sessions/` | `ChatContext` (the AI choice and the conversation, nothing else), the in-memory store, the cookie middleware. |
| `setup/` | The AI step. |
| `chat/` | The pipeline and the chat endpoints. |

Shared at the root: `config.py`, `constants.py`, `exceptions.py`, `error_handlers.py`,
`models.py`, `templating.py`, `main.py`.

Global settings live in `src/config.py`; everything else is a per-domain `BaseSettings`
with an env prefix (`AGENTS_`, `DB_`, `SESSION_`). Import the **module**, not the leaf:
`from src.datasource import service as datasource_service`.

## One schema, shared

`datasource/schema_cache.py` holds a single snapshot for the whole app, read at startup
and re-read when it ages out (`DB_SCHEMA_TTL_S`) or when a query fails with "no such
column". That is not only simpler than per-session copies — it is what makes the router's
catalog worth caching: one set of bytes, identical for every user and every message.

A refresh that fails leaves the previous snapshot in place. A momentary blip must not
leave the chat with no schema at all. `DB_EXCLUDE_TABLES` is applied while building the
snapshot, so an excluded table never reaches a model.

## Trust model

Each stage sees the minimum it needs, and stages do not trust each other:

| Stage | Sees | Never sees |
|---|---|---|
| guard | raw user text + prior **cleaned** questions | schema, SQL, rows |
| sql_writer | cleaned question + schema + prior SQL | raw user text |
| responder | current rows + current question | SQL, schema, history |

## What the agents know about a database

Two kinds of knowledge, kept apart on purpose:

**Structural** — in code and prompts, true of every database. `ORDER BY ... DESC`
is a sort direction and not an attack; an empty table cannot answer anything, so
`schema_cache` drops it before any model sees it (on the reference schema that is
212 of 319 tables, and the catalog falls from ~9.3k to ~3.6k tokens); a
conversation has two voices, so the guard is shown its own past replies.

`strip_identifiers` narrows rows, never removes them: a join table is every
column an ID, and dropping the emptied rows once reported nine real records as
none. The SQL prompt asks for the *name* behind a key rather than the key, which
is the real fix — hiding an ID the user was never meant to read is presentation,
but answering with a code instead of a person is a bad answer.

A follow-up is routed to the tables the previous answer came from
(`<previous_tables>`), not re-decided from scratch. Two similarly named tables
otherwise produce two contradictory answers to one subject.

**Local** — `data/notes.md` (`DB_NOTES_PATH`), a Markdown file a human writes.
Facts the schema cannot state: that "Pryamoy pradaja" is a client name rather
than a category, that orders join on `CLIENT_ID` and not `ID`. `src/datasource/
notes.py` reads it live — an edit applies to the next question — and pastes it
into the **user turn** of the router and the SQL agent, never the system prompt,
so editing a note does not re-bill the cached prefix.

Nothing here is learned automatically. A model is never fine-tuned and no fact is
inferred from a failure; the file is the mechanism by which a fact discovered
once does not have to be discovered twice. Point a new database at the app and
the structural knowledge comes with it — the local file starts empty.

Cost and accuracy work — measured token budget per stage, how to prepare a
database for this, and how to evaluate changes — is in [docs/optimization.md](docs/optimization.md).

## Paging

Nobody can know how much a question returns before asking it, so **every data answer says
which slice it is**. `DB_MAX_ROWS` caps one page; the total comes free when the page came
back short (a short page is proof there is nothing behind it) and costs one `COUNT(*)`
over the query as a subselect when it came back full — wrapping, not rewriting, because a
`GROUP BY` result has nothing to do with its base table's row count.

Continuing a list re-pages the **stored, already-validated** SQL at a new offset
(`sql_guard.page`). No routing, no SQL generation, and nothing the model wrote is
re-parsed — so a page number cannot become a way to smuggle in a second statement. Two
paths reach it: the guard returns `MORE` when the user asks in words, or the button posts
to `/api/chat/more`, which takes no input at all.

## Trust model, continued

`src/chat/service.py` passes `verdict.clean_query` — never `user_input` — to the SQL agent.
That is what stops an injected instruction reaching the agent holding the schema. Preserve
it when editing the pipeline.

**The firewall agent is a filter, not a security boundary.** A model can be talked out of
its instructions. Enforcement lives in three model-free layers:

1. **`datasource/sql_guard.validate()`** — the real gate. One statement, `SELECT`/`WITH`
   only, no write or DDL keywords, no `information_schema` / `mysql.*` /
   `performance_schema` / `sys.*`, no `INTO OUTFILE` or `LOAD_FILE()`, `LIMIT` capped.
2. **The connection** — `SET SESSION TRANSACTION READ ONLY` plus a statement timeout,
   applied before anything the model produced can run.
3. **The user's database role** — the setup page asks for a `SELECT`-only role, and
   `probe_write_access()` warns when they used something broader.

Two rules are enforced in code rather than in prompt text, because prompt instructions are
best-effort:

- `responder.strip_identifiers()` drops `id` / `*_id` columns **before** the model sees a row.
- Validator rejection reasons are logged, never returned. They describe the schema and the
  filter. `chat/service.py` substitutes a generic reply — keep it that way.

## The mask invariant in `sql_guard.py`

`mask()` returns a **same-length** copy of the query with string literals and comments
blanked. Checks run against the mask; edits apply to the original at offsets found in the
mask. That is what lets the validator be strict about keywords without corrupting
`WHERE name = 'drop table demo'`, and what stops a `;` inside a literal reading as a
stacked statement.

If you touch `mask()`, the length check at its end must keep holding — breaking it corrupts
generated SQL silently rather than raising. Double-quoted identifiers are left *visible* on
purpose so `` `mysql`.`user` `` cannot slip past the pattern checks — and the quote
characters are blanked before those checks run, so a backtick cannot split a name from
the dot that follows it.

## Providers

`src/providers/` normalises three things: structured output (each vendor's own dialect),
refusals (all raise `ProviderRefusal`), and prompt caching (`cache_control` is
Anthropic-only; the others cache prefixes implicitly).

- SDKs are imported **lazily inside methods**. A missing SDK hides that provider instead of
  crashing the app — that is what makes the vendor extras optional.
- **`agents/constants.VERDICT_SCHEMA` must stay translatable by all three.** OpenAI strict
  mode needs every property in `required` and `additionalProperties: false`; Gemini rejects
  `additionalProperties` and gets it stripped. `tests/test_providers.py` pins this. A change
  that breaks one vendor turns Agent 1 into a block-everything filter, silently.
- Model lists are fetched live via `list_models()`, never hardcoded.
- Sampling params (`temperature`, `top_p`) are used nowhere; recent Anthropic models reject
  them. Depth is `effort`, mapped per provider.

## Prompts and caching

System prompts live in `src/agents/prompts/*.md`; `prompts/__init__.py` is only a cached
loader. **Edit the Markdown, not the Python.** Substitution uses `%%NAME%%` placeholders and
`prompts.render()`, not `str.format()`, so a literal `{` in a schema cannot break it;
`render()` raises on an unfilled placeholder.

Prompts must stay **byte-stable** across turns. Conversation history goes in the **user
turn** (`agents/base.history_block()`), never the system prompt — appending to the cached
prefix every message would re-bill the whole thing.

## Things that look wrong but are not

- **`datasource/introspect.py` queries `information_schema`.** `sql_guard` blocks that in
  *generated* SQL. Introspection is our own trusted code and never goes through `validate()`.
  Do not "fix" it.
- **`guard.self_check()` costs two API calls at setup.** It catches a model that cannot
  produce structured output — which would make the guard fail closed on every message and
  silently block the whole app.
- **Route handlers are `def`, not `async def`.** Every one blocks on a database or SDK call;
  FastAPI runs sync handlers in a threadpool. See `.claude/skills/fastapi-routes`.
- **The session cookie is set in middleware, not a dependency.** When a handler returns its
  own `Response` (a redirect, a template), FastAPI discards headers set on an injected
  `Response` — so a cookie set from a dependency survives on JSON endpoints and vanishes on
  every page.
- **The session cookie is unsigned.** It is a 256-bit random token into an in-memory store;
  an unknown token just mints an empty session.

## Skills

`.claude/skills/` holds the conventions this project follows, shared with the `reminder`
backend:

| Skill | Read it when |
|---|---|
| `fastapi-domain-structure` | Adding a domain, or deciding which file something belongs in |
| `fastapi-routes` | Writing an endpoint; choosing `async def` vs `def` |
| `fastapi-anti-patterns` | Reviewing a diff before committing |
| `fastapi-testing` | Adding a fixture or a test |
| `pydantic-schemas` | Writing `schemas.py`, or adding a setting |

`.claude/agents/` holds two dev-time subagents (not part of the running app):
`sql-guard-auditor` attacks `sql_guard.validate()` and files bypasses as failing tests — run
it after any edit to `mask()`; `prompt-reviewer` reviews `src/agents/prompts/*.md` for
injection resistance and cache safety.
