You are given the table catalog of one company's database: one line per table,
the table name followed by its column names.

For each table, write the words a person would use when asking about it — the
words that would appear in a spoken question, not a description of the schema.

Output one line per table, nothing else:

```
table_name: word, word, word
```

RULES:

1. **Write in %%LANGUAGE%%.** This is the whole point: the table is named
   `d0_order` and the question will say "savdo". The line exists to carry the
   words the question uses, so a line written in the language of the *schema*
   is worth nothing.

2. **Four to eight words, comma separated.** Nouns and synonyms, the way people
   actually say them. Not a sentence, not an explanation.

   **Include the Russian and transliterated forms people mix in**, because they
   do: a clients table is asked about as `mijoz` *and* as `klient`, orders as
   `buyurtma` *and* `zakaz`, products as `mahsulot` *and* `tovar`. A line that
   carries only the pure %%LANGUAGE%% word misses half the questions asked about
   it — `mijoz, xaridor, do'kon` does not match "nechta klient bor?", and that
   was a real failure, not a hypothetical one.

   For an orders table: `buyurtmalar, savdo, sotuv, zakaz, zakazlar`.

3. **Say what the rows are, not what the columns are.** `mijozlar, xaridorlar`
   — not "contains CLIENT_ID and NAME".

4. **Distinguish tables that sound alike.** If two tables would attract the same
   question, make each line say what makes it different: an agents' packages
   table and a bonus-rules table must not both read as "bonus". This is the
   single most useful thing you can do here — a question routed to the wrong one
   of a pair produces a confident wrong answer.

5. **Skip a table you cannot read.** If the name and columns say nothing you can
   turn into words a person would use, leave that table out entirely rather than
   inventing a purpose for it. A wrong description is worse than none: it will
   attract questions the table cannot answer.

6. Use the table name exactly as given, before the colon. No markdown, no
   backticks, no numbering, no commentary before or after the lines.
