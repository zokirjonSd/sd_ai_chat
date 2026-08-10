# Making it cheaper and more accurate

Measured on `dbt_ambqarshi` (319 tables, 107 with data), 2026-08-04. Token counts
are chars/4 — rough in absolute terms, but consistent enough to compare against
each other, which is what decisions are made from.

## Where the tokens go today

One data question costs about **15,400 input tokens** across four model calls:

| Stage | Fixed | Variable | ≈ total |
|---|---|---|---|
| guard | 1,493 (prompt) | history + input | ~1,600 |
| router | 671 + **3,615 catalog** | notes 533 + history | ~4,800 |
| sql_writer | 671 | DDL 1,376 + notes 533 + past SQL | ~2,700 |
| responder | 671 | **rows 5,601** | ~6,300 |

Two items are 60% of the bill: the **result rows** sent to the answering agent,
and the **catalog** sent to the router. Everything else is noise by comparison —
optimise those two before touching anything else.

---

## 1. Stop paying the model to format a table (biggest single win)

The answering agent receives 200 rows of JSON and re-types them as Markdown.
That is 5,601 tokens in, ~4,000 out, and every figure is retyped by a language
model — which is also where quiet transcription and rounding errors come from.

**Render the table in code.** Send the model a small sample (10–20 rows) plus the
column names and the row count, ask it for the *sentence* around the table, and
build the table itself deterministically from the full result set.

- Cost: ~5,600 → ~600 input tokens, and output drops by roughly the same.
- Accuracy: numbers stop passing through a model at all.
- Trade-off: the model can no longer decide which columns matter. Since the SQL
  agent is already told to select only what was asked, that decision has already
  been made one step earlier.

Cheaper variant if the table must stay model-written: **send rows as CSV, not
JSON**. Column names appear once instead of once per row — measured here at
3,107 vs 5,601 tokens, **45% less**, for a one-line change.

## 2. Prompt caching — already half done, worth finishing

The catalog is identical for every user and every message, which is exactly what
a cache is for. `providers/anthropic.py` marks the system prompt with
`cache_control`; OpenAI and Gemini cache long prefixes automatically. On a cache
hit the catalog costs ~10% of its listed price.

The invariant this depends on: **the system prompt must stay byte-stable**.
Anything volatile — history, notes, the question — belongs in the user turn.
That rule is already followed; the thing to protect is that it stays followed.
One template variable that renders a timestamp into a system prompt silently
turns every message into a cache miss.

Worth verifying in practice: log `cache_read_input_tokens` from the Anthropic
response and confirm it is non-zero on the second message of a session.

## 3. Answer repeat questions without regenerating SQL

People ask the same twenty questions. Keep a **query memory**: normalised
question → the SQL that worked, plus the tables it used.

- Exact hit: skip the router and the SQL agent entirely. 4 calls → 1 (or 0, if
  the answer text is cached too).
- Near hit (embedding similarity): don't reuse the SQL, but put the 3 closest
  question→SQL pairs into the SQL agent's prompt as examples. This is the
  standard accuracy win in text-to-SQL — worth more than any prompt wording
  change, because it teaches join paths by example rather than by instruction.

This is also where the app can genuinely learn: a query that produced an answer
the user did not complain about is evidence, and it accumulates.

## 4. Use a smaller model where the task is classification

Guard and router are classification, not reasoning. SQL generation is where the
capable model earns its price. Per-agent model selection (the config already has
per-agent *effort*) typically cuts cost 40–60% with no measurable accuracy loss —
but only if it is measured, which needs section 6.

---

## How to prepare the database

Everything below is work on the database, not the app, and it is worth more than
any prompt change. The model sees names and types; anything not in the schema, it
has to guess.

**1. Add foreign keys — or write the join map down.** Wrong join paths are the
largest single source of wrong SQL here. `d0_order.CLIENT_ID → d0_client.CLIENT_ID`
is not declared anywhere, so the router expands nothing and the SQL agent guesses;
it guessed `ID` and got zero rows. Real `FOREIGN KEY` constraints let
`expand_with_foreign_keys()` do this automatically. Where constraints are not
possible, `data/notes.md` is the manual substitute.

**2. Comment the tables and columns — now the highest-value thing on this list.**
Introspection reads `TABLE_COMMENT` and `COLUMN_COMMENT`, the table comment goes
on the catalog line and the column comment into the DDL:

```sql
ALTER TABLE d0_order COMMENT 'buyurtmalar, savdo, sotuv, zakaz';
ALTER TABLE d0_client MODIFY balans DECIMAL(12,2) COMMENT 'joriy qarz; manfiy = bizga qarzdor';
```

A dozen words on an ambiguous column is the cheapest accuracy there is — a few
tokens each, and it removes exactly the guesses that produce confident wrong
answers.

**Write them in the language people ask questions in.** This is the measured
part. On nine real tables and six real Uzbek questions, asking which table each
question needs:

| Retrieval | Schema as it is | With Uzbek comments |
|---|---|---|
| Word overlap (no dependency) | **0 of 6** | **6 of 6** |
| Local embedding model (~500 MB) | 4 of 6, scores at noise level | 6 of 6 |

The schema is English and the questions are Uzbek, so `d0_order` and "savdo"
share nothing — not one word, and not enough meaning for a small multilingual
model either. A comment is the only place the schema can carry the words the
question is asked in.

Two things follow. The embedding model buys nothing a comment does not: once the
words are there, free word overlap matches it, which is why there is no ML
dependency in this repo. And comments help the layer that exists *today* — the
LLM router reads the catalog, so a commented table is easier for it to pick too,
with no code change at all.

**3. Create views for the questions people actually ask.** `v_sales_by_month`,
`v_client_balance`, `v_agent_performance`. A view is one name in the catalog and
needs no joins, so it is cheaper *and* harder to get wrong than the query it
replaces. Twenty views covering the top twenty questions changes the character of
the whole system.

**4. Exclude what cannot answer anything.** Empty tables are dropped
automatically (212 of 319 here). Log, audit, sync and staging tables should go in
`DB_EXCLUDE_TABLES` — they inflate the catalog and occasionally get picked.

**5. Fix names that collide in meaning.** `d0_bonus` (bonus rules) and
`d0_agent_paket` (agents' packages) both read as "bonus packages", and the router
chose the wrong one. Renaming, or a view with an unambiguous name, fixes it at
the source rather than in a prompt.

**6. Keep one obvious display column per table.** `NAME`, `FIO`, `TITLE`. A table
whose rows can only be identified by a join is a table whose answers read as
codes.

---

## How to know whether any of this worked

**A golden question set is the highest-value thing to build next.** 50–100 real
questions with an expected answer or expected SQL, run on every change,
reporting accuracy and tokens per question. Without it, every prompt edit is a
guess, and the ones that make things worse are invisible.

Collect them from real use, not imagination: log every question with its routed
tables, generated SQL, row count and final answer. The failures in this project
so far — `DESC` blocked, empty tables, split routing, IDs stripping rows away —
were all found by a person noticing a bad answer. A test set finds them the same
day instead.

**Add a thumbs up/down to each answer.** Downvotes become a review queue; each
reviewed one becomes either a line in `data/notes.md`, a golden test, or a bug.
That is what turns many testers into a signal instead of a pile of complaints.

**Many testers, few questions each, is worth more than the reverse.** Different
people phrase the same intent differently, and phrasing is what the guard and
router actually see.

---

## Search terms

For GitHub and for asking another model:

**Text-to-SQL systems** — `vanna-ai/vanna` (RAG over question→SQL pairs),
`eosphoros-ai/DB-GPT`, `defog-ai/sqlcoder`, `Dataherald/dataherald`,
`Canner/WrenAI`.

**Benchmarks and evaluation** — `Spider text-to-SQL`, `BIRD-bench`,
`spider-realistic`, `execution accuracy vs exact match SQL`.

**Techniques** — `schema linking text-to-sql`, `few-shot retrieval sql
generation`, `self-consistency sql`, `execution-guided decoding`,
`query re-ranking sql`, `LLM as judge evaluation`.

**Cost** — `anthropic prompt caching`, `contextual retrieval anthropic`,
`prompt caching cache_read_input_tokens`.

---

## Order of work

Ranked by (value ÷ effort), highest first:

1. ~~Logging~~ — **done**: `src/chat/journal.py` writes one JSON line per
   question with per-stage milliseconds. The golden question *set* is still to
   build, but the raw material now accumulates on its own.
2. ~~Table rendered in code~~ — **done**: `agents/responder.py` draws the table
   from the full result and sends the model a sample. Measured on 200×3 rows:
   3,272 → 160 input tokens, and the ~3,300 output tokens it spent re-typing
   them are gone, which is the larger half — output is generated one token at a
   time.
3. Column comments and foreign keys on the 20 tables people ask about.
   **Also unlocks lexical routing**: a question is Uzbek and a table is
   `d0_order`, so word overlap between them is exactly zero today (measured:
   4 of 4 real questions matched nothing). Uzbek table and column comments would
   change that, and are worth more than any prompt edit.
4. Views for the top questions.
5. ~~Retrieved few-shot examples~~ — **done**: `datasource/examples.py`, ranked
   by rare shared words, stemmed to five letters so Uzbek endings do not hide a
   match. **Query memory (exact hit) is the remaining half** — reuse the stored
   SQL when a `clean_query` repeats verbatim, skipping the router and the SQL
   agent. Worth building once the journal shows questions actually repeat.
6. Verify cache hits; then per-agent model selection.

**Also done, and not on the original list:** one corrective retry when the
database rejects the generated SQL (`<previous_attempt>`). It was found while
deciding whether to build it — those errors were not being caught at all, so a
`ONLY_FULL_GROUP_BY` from the SQL agent left the user with a 500 and left the
journal with nothing. `jq 'select(.retried)' data/questions.jsonl` counts how
often it fires and whether the second attempt worked; if it fires a lot, the
fault is upstream in the prompt or the schema, not in the retry.
