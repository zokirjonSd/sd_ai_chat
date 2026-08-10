# RUN.md

How to get `sd_ai_chat` running locally. Every command below was executed in this
repo and works as written; run them from the project root.

## Prerequisites

- Python **3.11+** (this checkout runs 3.13.9 in `.venv`)
- A reachable MySQL/MariaDB server holding the database named in `DB_NAME`
- No AI key needed to *start* — each user pastes their own in the browser

## 1. Environment

The virtualenv already exists. Create it only on a fresh clone:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev,all]'     # 'all' = anthropic + openai + gemini SDKs
```

Only need one provider: `pip install -e '.[dev,anthropic]'`. A provider whose SDK
is missing is hidden from the picker instead of crashing the app.

Every command here can also be run without activating, by prefixing `.venv/bin/`
(e.g. `.venv/bin/pytest`). That is what the examples below do.

## 2. Configuration

`.env` is already present. On a fresh clone:

```bash
cp .env.example .env
```

`DB_NAME` is the only required value; everything else has a default. What `.env`
actually sets here — the rest of the file is defaults:

| Key | Value here |
|---|---|
| `ENVIRONMENT` | `LOCAL` — anything but `LOCAL`/`STAGING` hides `/docs` |
| `APP_NAME` | `Sales Doctor AI` |
| `DB_NAME` | `dbt_ambqarshi` |
| `DB_HOST` / `DB_PORT` | `127.0.0.1` / `3306` |
| `DB_USER` | `root` |

`.env.example` documents every optional knob — read it there rather than
duplicating it. There are four prefixes: `AGENTS_`, `DB_`, `CHAT_`, `SESSION_`.

For anything but local work, use a `SELECT`-only database role:

```sql
CREATE USER 'chat_ro'@'%' IDENTIFIED BY '...';
GRANT SELECT ON your_db.* TO 'chat_ro'@'%';
```

## 3. Run the server

```bash
.venv/bin/uvicorn src.main:app --reload --port 8000
```

A healthy start looks like this — the table count is the proof the database
connected:

```
INFO     src.datasource.schema_cache: 107 of 319 tables hold data
INFO     src.datasource.schema_cache: schema loaded: 107 tables
INFO     src.main: connected to root@127.0.0.1:3306/dbt_ambqarshi -- 107 tables
INFO:     Application startup complete.
```

Then open <http://127.0.0.1:8000> — it redirects to the AI setup page. Pick a
provider, paste your key, and you land in the chat.

Run it detached and keep the log:

```bash
.venv/bin/uvicorn src.main:app --reload --port 8000 > /tmp/uvicorn.log 2>&1 &
tail -f /tmp/uvicorn.log
```

Stop it:

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN     # find the pid
kill <pid>
```

## 4. URLs

| URL | What it is | Status when unconfigured |
|---|---|---|
| `/` | Entry point | `303` → `/setup/ai` |
| `/setup/ai` | Choose provider, paste key | `200` |
| `/chat` | The chat page | `303` → `/setup/ai` until an AI is set |
| `/healthcheck` | JSON liveness + schema state | `200` |
| `/docs` | Swagger UI (`LOCAL`/`STAGING` only) | `200` |

Quick check that the app is up and the schema loaded:

```bash
curl -s http://127.0.0.1:8000/healthcheck
# {"status":"ok","sessions":2,"schema_ready":true,"tables":107}
```

JSON endpoints (used by the page, not meant to be typed by hand):
`POST /api/models`, `POST /api/chat`, `POST /api/chat/more`,
`POST /api/chat/new`, `POST /api/chat/open`, `POST /reset`.

## 5. Files under `data/`

Three files, all optional, none of them checked in with your content in mind:

| File | Setting | What it is |
|---|---|---|
| `notes.md` | `DB_NOTES_PATH` | Hand-written facts the schema cannot state. Read **live** — an edit applies to the next question, no restart. |
| `examples.md` | `DB_EXAMPLES_PATH` | Worked question → SQL pairs. Also read live. Every pair goes through `sql_guard.validate()` before it can reach a prompt, so a broken example is dropped rather than taught. |
| `questions.jsonl` | `CHAT_JOURNAL_PATH` | One JSON line per answered question: the question, routed tables, SQL, row count, ms per stage. Created on the first answer. **Gitignored** — it is operator data. Set the path to `""` to turn it off. |

The journal never records result rows or the answer's table, only the sentence
above it (`CHAT_JOURNAL_ANSWER_CHARS`). Read it when you want to know where the
time and the tokens went:

```bash
tail -1 data/questions.jsonl | .venv/bin/python -m json.tool
```

## 6. Tests and lint

```bash
.venv/bin/pytest                              # 268 tests, all offline
.venv/bin/pytest tests/test_chat.py -v        # one module
.venv/bin/pytest -k mask_preserves_length     # one behaviour
.venv/bin/pytest -p no:warnings               # quiet the httpx deprecation noise

.venv/bin/ruff check src tests                # currently clean
.venv/bin/ruff format src tests               # 2 files are unformatted right now
```

The suite needs no API key, no database, and no network — `tests/conftest.py`
fakes the provider and the database, and points the journal at a temp directory
so a test run cannot seed your real `data/questions.jsonl`. Everything else runs
for real. Keep it that way.

After touching `src/datasource/sql_guard.py` — especially `mask()` — run the
`sql-guard-auditor` subagent as well; `ruff` and `pytest` will not catch a
validator bypass.

## 7. When it does not start

| Symptom | Cause | Fix |
|---|---|---|
| `Address already in use` | Something already on 8000 | `lsof -nP -iTCP:8000 -sTCP:LISTEN`, kill it, or `--port 8001` |
| No `connected to ...` log line | Database unreachable or wrong `DB_*` | Check MySQL is up and `.env` matches |
| `schema_ready: false` | Startup introspection failed | Read the traceback in the uvicorn log |
| Provider missing from the picker | Its SDK is not installed | `pip install -e '.[dev,all]'` |
| `/docs` returns 404 | `ENVIRONMENT` is not `LOCAL`/`STAGING` | Intentional — set it back for local work |
| No `data/questions.jsonl` appears | Nothing answered yet, or `CHAT_JOURNAL_PATH=""` | Ask one question; a write failure is swallowed on purpose so it cannot break a turn |

## Notes

- `--reload` watches the project root, so editing `src/agents/prompts/*.md`
  restarts the server too. `data/notes.md` and `data/examples.md` do **not** need
  it — they are re-read per question.
- Architecture, the trust model, and the reasoning behind each mechanism are in
  [AGENTS.md](AGENTS.md); cost and accuracy work is in
  [docs/optimization.md](docs/optimization.md).
