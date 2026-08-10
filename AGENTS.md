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

pytest                               # 291 tests, all offline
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
| `chat/` | The pipeline, the chat endpoints, and the question journal. |

Shared at the root: `config.py`, `constants.py`, `exceptions.py`, `error_handlers.py`,
`models.py`, `templating.py`, `main.py`.

Global settings live in `src/config.py`; everything else is a per-domain `BaseSettings`
with an env prefix (`AGENTS_`, `DB_`, `SESSION_`, `CHAT_`). Import the **module**, not the leaf:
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
| sql_writer | cleaned question + schema + prior SQL + distinct values of **one routed column**, on request | raw user text |
| responder | current rows + current question | SQL, schema, history |

The one thing `sql_writer` may see of the data is a short list of distinct
values from a single column it names — see *Checking a name before filtering on
it* below. The boundary that matters here is unchanged: it still never sees raw
user text, which is what stops an injection reaching the agent holding the schema.

## What the agents know about a database

Two kinds of knowledge, kept apart on purpose:

**Written into the schema itself** — `TABLE_COMMENT` and `COLUMN_COMMENT`, read
by `introspect.py`: the table comment goes on the catalog line the router reads,
the column comment into the DDL the SQL agent reads. Write them in the language
questions are asked in. Measured on nine real tables and six real Uzbek
questions, picking the right table went from **0 of 6 to 6 of 6** on plain word
overlap once the comments were there — `d0_order` and "savdo" share nothing, and
a comment is the only place the schema can carry the words the question uses. A
local embedding model scored 4 of 6 without them and 6 of 6 with them, which is
why there is no ML dependency here: the comment is the variable that matters,
not the retriever. See [docs/optimization.md](docs/optimization.md).

`data/table_notes.md` (`DB_DESCRIPTIONS_PATH`) is the same words for a database
nobody wants to alter. `agents/schema_describer.py` writes one line per table —
**once per schema**, cached against a hash of the table names, so a migration
costs one call and a question costs none. A failure is remembered in memory too:
without that, a schema the model cannot describe would be retried on every
question, turning a one-off into a permanent tax. Generated lines fill only the
tables the database did not comment itself, and a line corrected by hand
survives the next regeneration.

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

`data/examples.md` (`DB_EXAMPLES_PATH`) is the same idea one step further: a note
*states* a join, an example *shows* it, as the query someone would have to write.
Wrong join paths are the largest single source of wrong SQL, and a join is taught
better by a worked query than by a sentence. `src/datasource/examples.py` sends
only the pairs whose words resemble the question, ranked so a word appearing in
every example counts for almost nothing and a rare one counts for all of it —
retrieval with no embeddings, no model call and no vector store. Words are
matched on their **first five letters**: Uzbek and Russian are agglutinative, and
matching whole words scored `agent` and `agentlarning` as unrelated, so a
question about agent packages retrieved nothing while its example sat in the
file. Every pair is run through `sql_guard.validate()` before it is kept — an
example lives in a prompt, so a bad one teaches the wrong thing on every later
request.

Nothing here is learned automatically. A model is never fine-tuned and no fact is
inferred from a failure; these files are the mechanism by which a fact discovered
once does not have to be discovered twice. Point a new database at the app and
the structural knowledge comes with it — the local files start empty.

Cost and accuracy work — measured token budget per stage, how to prepare a
database for this, and how to evaluate changes — is in [docs/optimization.md](docs/optimization.md).

## Answering a question asked before

`datasource/memory.py` keeps the SQL that answered each question. An exact
repeat runs it again and skips both the router and the SQL agent -- four model
calls become two. Measured on this database a data question costs about 5.2
seconds and **98% of it is waiting for a model**; the database itself answers in
60ms, which is why this is the largest speed lever there is.

**Exact, not similar.** The match is on the guard's `clean_query`, already
resolved and standalone, normalised no further than case, whitespace and
punctuation. "Sales last month" and "sales this month" differ by one word and
mean different things. Similar questions are served by `examples.py`, which
*shows* them to the SQL agent rather than trusting them.

Only a query that returned rows is kept -- an empty result is not proof the SQL
was right. A stored query is validated by `sql_guard` again before it runs, and
anything that stops it running drops the entry and falls back to the full
pipeline, so a migration turns a fast answer into a slower one rather than a
broken one. The journal records `from_memory`. `DB_MEMORY_MAX=0` turns it off.

What this does *not* do is make a wrong answer right. For an identical question
the model would almost certainly write the same SQL again, so reuse adds no
error that was not already there -- but it does freeze one, which is why the
file is plain text a person can edit or delete.

## Routing without a model

`table_router.by_words` answers first, and when it answers the router's model
call does not happen. It is the one call the pipeline can skip outright, and it
is only possible because every table carries a line of words a question might
use -- see the descriptions above.

It refuses far more readily than it answers, because a wrong route is the most
expensive mistake here: the SQL agent is handed tables that cannot answer the
question and says so confidently. Three conditions, all of which must hold:

- **A distinctive word matched** (`ROUTE_MIN_SCORE`). A word is worth
  `1 / tables containing it`, so `name`, `id` and `date` are worth almost
  nothing. Without this, a question whose only match is a word every table
  shares explains 100% of itself and names no table.
- **The words explain most of the question** (`ROUTE_MIN_COVERAGE`), counting
  only words that name something. "Eng ko'p buyurtma bergan mijozlar kimlar?"
  is five stems and three of them -- eng, bergan, kimlar -- name nothing in any
  schema and never will. Counting those put every real question below any
  useful threshold, which is what they did.
- **Everything close to the winner comes too** (`ROUTE_NEAR_RATIO`). "Which
  clients ordered most" is two tables and one of them answers nothing.

And one more, about the conversation rather than the question: **a follow-up
must not quietly change which tables answer a subject.** Words have no memory,
so when they lead somewhere other than the tables the last answer came from,
the fast path steps aside. That is the guard against "you have 9 bonus
packages" followed by "you have none" -- the same subject reaching a different
table, with neither answer aware of the other. The model router is given
`<previous_tables>` and keeps the thread. A genuine change of subject costs one
model call, which is the right price for the one case that can contradict
itself.

Anything short of that falls through to the model, which is what ran before and
still reads the notes. **And when it does answer but the SQL agent then says the
question cannot be answered from those tables, the model is asked anyway.** That
is not a fourth threshold; it is the admission that no threshold works. "Qarshi
shahar nechta klient bor?" matched `shahar`, reached the city tables without
`d0_client`, and read as 100% covered -- because `klient` is not one of the
words that table is described by, and a content word the schema does not know
looks exactly like a filler word it never will. The shortcut is checked by its
result instead, and a wrong one costs the call it tried to save. The journal records `routed_by` as `words` or `model`: a
shortcut nobody can measure is a shortcut nobody should trust.
`AGENTS_ROUTE_BY_WORDS=false` turns it off.

## Checking a name before filtering on it

Someone asks about "Pryamoy pradaja"; the column holds `Прямой прадажа`; the SQL
agent writes `WHERE NAME = 'Pryamoy pradaja'` and gets nothing. "There are none"
is then reported confidently, and it is wrong. `data/notes.md` has a section
written by hand to patch exactly this, one name at a time.

The agent can now ask instead of guessing, with a single line:

```
LOOKUP: d0_client.NAME ~ pradaja
```

**It asks; it does not write the query.** Vanna lets the model write and run an
intermediate `SELECT`; `datasource/lookup.py` builds the statement in code from
what the model *named*, and three things bound it:

1. **The table must be one the router already chose** — the lookup can only see
   what this question was already going to see, so it cannot explore the schema.
   Asserted on the *database call*, not on an empty result: an unreachable
   database also returns nothing.
2. **The column must exist on that table**, checked against the snapshot.
3. **The search text is filtered to a whitelist, not escaped.** A quote or a
   backslash is *removed*, so there is no escaping left to get wrong, and the
   built query still goes through `sql_guard.validate()` like every other.

One lookup per question (`allow_lookup=False` on the follow-up call), so a
lookup can never answer itself with another. `DB_LOOKUP_MAX_VALUES=0` disables
the mechanism.

## One corrective attempt

A query the database rejects on its own terms — `ONLY_FULL_GROUP_BY`, an
ambiguous column after a join, a function this server does not have — is handed
back to `sql_writer` **once**, with the error, inside `<previous_attempt>`. These
are the ordinary mistakes a model makes writing SQL and the ones it can nearly
always fix when told which.

Three rules hold it in place:

- **Exactly once.** A model that cannot fix it on the second look does not fix it
  on the fifth, and every attempt is a call the user waits for.
- **The corrected query is validated like any other.** It goes through
  `sql_guard.validate()` again — the retry buys another chance at being *right*,
  never at being allowed.
- **The error reaches the model, never the user.** It names tables and columns,
  the same reason validator rejections are logged and not returned.

`datasource/service.run_select` is what makes this reachable: a driver error that
is not in `STALE_SCHEMA_ERRNOS` now becomes `QueryFailed` instead of a raw
`pymysql.Error`. It used to travel straight past `ask()` — whose docstring
promises it never raises for an ordinary failure — and out through FastAPI's
catch-all as a **500 with no journal entry**. Paging catches `QueryFailed` too,
but does not retry: nothing was regenerated there, so there is nothing to correct.

## The question journal

`src/chat/journal.py` appends one JSON line per answered question
(`CHAT_JOURNAL_PATH`, `""` to disable): the raw question, the cleaned one, the
routed tables, the SQL, the row count, and **milliseconds per stage**. It exists
because without it every prompt change is a guess and the ones that make things
worse are invisible — every failure fixed here so far was found by a person
noticing a bad answer.

**The result rows are never written, and neither is the table.** Since the table
is now drawn in code it is part of the answer text, so `_sentence()` splits the
answer at the blank line and keeps only the prose. Truncating alone was not
enough: 200 characters of a 200-row answer was 190 characters of somebody's
customer list. Counts are kept; data is not.

Writing is wrapped so a failure can never break a turn, and `tests/conftest.py`
points the path at a temporary directory — otherwise a test run would seed the
operator's own file with fixtures.

## The answer's table is drawn in code

`agents/responder.py` builds the Markdown table from the **full** result set;
the model is sent a sample (`AGENTS_RESPONDER_SAMPLE_ROWS`) and writes only the
sentence above it. It used to re-type all 200 rows: ~3,300 tokens in and ~3,300
out on the reference dump, the largest item on the bill and the slowest step in
the app, because output is generated one token at a time. Figures no longer pass
through a model on their way to the screen, so transcription and rounding errors
cannot happen at all.

Two rules the renderer must keep: a `|` in a value is escaped (`static/
markdown.js` splits on unescaped pipes only — an unescaped one opens a column
and silently shifts every cell after it), and a result of three cells or fewer
gets no table, because the model already has it and a border around one number
is noise.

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
- Model lists are fetched live via `list_models()`, never hardcoded. Gemini
  needs a second step: `ListModels` returns everything Google has published,
  including generations it will not serve to a new key -- reported as a 404, or
  on the free tier as a 429 with `limit: 0`. `gemini._usable` drops those on two
  live signals, not a list of names: a description saying the model is retired,
  and a generation older than the newest two (worked out from the list itself,
  so a new generation moves it on its own). `-latest` aliases are always kept --
  they point at what Google serves today. Without this a picker offers twenty
  models of which three answer, and the user finds out one failed setup at a time.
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
