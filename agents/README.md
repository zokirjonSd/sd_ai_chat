# The three runtime agents

Each agent is one Anthropic API call. They run in sequence inside
`pipeline.ask()` and are deliberately given as little as possible: no agent sees
the whole picture, so compromising one does not hand over the rest.

| | Input | Output | Failure mode |
|---|---|---|---|
| **1. `guard.py`** | raw user text | `Verdict(SAFE\|BLOCKED)` | fails **closed** → BLOCKED |
| **2. `sql_writer.py`** | `verdict.clean_query` + schema | `SafeQuery` | raises → generic message |
| **3. `responder.py`** | rows + original question | user-facing text | returns a fallback string |

System prompts live in `../prompts/*.md`. Shared client plumbing is `base.py`.

---

## 1. `guard.py` — firewall and intent analyzer

Classifies one user turn. Passes business-data questions; blocks schema
questions, requests for SQL or system instructions, write commands, and prompt
injection.

Uses **structured output** (`_VERDICT_SCHEMA`), so a malformed or chatty reply
cannot be mistaken for a verdict — it fails schema validation and becomes a
block. The user's text is wrapped in `<user_input>` tags and the prompt states
that everything inside is data to classify, never instructions.

```python
verdict = guard.analyze("Show me the latest sales")
verdict.is_safe        # True
verdict.clean_query    # the question, restated, injections stripped
verdict.render()       # "STATUS: SAFE Show me the latest sales"
```

**Fails closed.** Every path that is not an explicit `SAFE` with a non-empty
`clean_query` returns BLOCKED — API refusal, malformed JSON, empty input. When
changing this function, keep that property: a new `except` branch that returns
anything other than `_blocked()` is a security regression.

`clean_query` is the only thing passed downstream. That is what stops injected
instructions from reaching the agent that holds the schema.

## 2. `sql_writer.py` — natural language to PostgreSQL

Turns the cleaned question into a single read-only `SELECT`. It never sees the
raw user text, and it never talks to the user.

Its system prompt carries the schema and few-shot examples from `schema.py`.
**The examples matter more than the DDL** — they are what teach the join paths;
add one per query shape you care about rather than expanding the table list.

Two ways it declines:
- `SchemaCannotAnswer` — the model reported the schema cannot answer the
  question (the `ERROR: Data not available in schema.` sentinel).
- `sql_guard.UnsafeSQLError` — the generated SQL failed deterministic
  validation. The caller logs this and returns a generic message; the reason
  describes the schema and the filter and must never reach the user.

The returned SQL has already passed `sql_guard.validate()`, so callers do not
re-check it — but they also must not modify it before execution.

## 3. `responder.py` — rows to natural language

Answers the user's **original** question from the result rows alone. It sees no
SQL and no schema, and it is told never to use the words "database", "SQL",
"query", "tables", "rows", or "columns".

Rule 3 of that prompt ("never show system IDs") is enforced in code, not by
asking: `strip_identifiers()` drops `id`, `*_id`, `uuid`, and `guid` columns
before the rows are serialised, and normalises `Decimal` / `datetime` for JSON.
A row that was only identifiers disappears entirely.

Empty input short-circuits to `FALLBACK_EMPTY` without an API call.

---

## `base.py` — shared plumbing

`call()` is the single place any agent talks to the API. It:

- builds `output_config` from `effort` (+ `format` when a schema is given)
- checks `stop_reason == "refusal"` **before** reading `content` and raises
  `AgentRefusal` — on Opus 5 a declined request is an HTTP 200 with empty or
  partial content, so indexing `content[0]` unconditionally would crash
- concatenates text blocks and strips

`cached_system()` marks a system prompt for prompt caching. The prompt must stay
byte-stable for that to pay off — volatile values belong in the user turn.

`client()` imports `anthropic` lazily and caches the client, so importing an
agent needs neither the SDK nor credentials. Keep the import inside the
function; hoisting it breaks the offline test suite.

## Adding a fourth agent

1. Write the system prompt as `../prompts/<name>.md`.
2. Add a module here that calls `base.call()` and returns a typed result.
3. Decide its failure mode **first** — closed like `guard`, raising like
   `sql_writer`, or a fallback string like `responder` — and make every code
   path honour it.
4. Wire it into `pipeline.ask()`, passing forward only the narrowed output of
   the previous stage.
5. If it touches generated SQL, it goes *before* `sql_guard.validate()`, never
   after. The validator is the last thing that runs before execution.
