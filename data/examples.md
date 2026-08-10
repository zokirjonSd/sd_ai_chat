# Worked examples for this database

Question → SQL pairs. A note in `notes.md` *states* a join; an example *shows*
it, written out as the query someone would actually have to write. The wrong
join path is the largest single source of wrong answers here, and a join is
taught far better by a worked query than by a sentence describing one.

The agents read this file live, so an edit takes effect on the next question.

## How this file is used

Only the examples that share vocabulary with the question are sent, closest
first — so the file can grow without every question paying for all of it. Words
that appear in most examples count for almost nothing; a rare, specific word
("paket", "photo", "balans") is what makes a match.

**Every example is validated before it is kept.** Anything that would not
survive `sql_guard` is dropped and logged, so a typo here cannot reach a prompt.

## Format

A pair is a line beginning `Q:` — the question, phrased the way someone would
actually ask it — followed by a line beginning `A:` and the SQL. Prose and
headings *between* pairs are ignored, so explain freely; do not put prose
between a `Q:` and its own `A:`, because the SQL runs to the next `Q:`.

Write the question the way a person asks it, not the way a developer would: the
match is on the words the user types. Endings do not matter — "agent",
"agentlar" and "agentlarning" all match each other.

(There is deliberately no `Q:`/`A:` sample in this section. Anything shaped like
a pair anywhere in this file *is* a pair, including inside a code fence.)

---

Q: Eng ko'p buyurtma bergan mijozlar kimlar?
A: SELECT c.NAME AS client, COUNT(*) AS orders
   FROM d0_order o
   JOIN d0_client c ON o.CLIENT_ID = c.CLIENT_ID
   GROUP BY c.NAME
   ORDER BY orders DESC
   LIMIT 200

Q: Qaysi oyda savdo eng yuqori bo'lgan?
A: SELECT DATE_FORMAT(o.DATE, '%Y-%m') AS month, SUM(o.SUMMA) AS total
   FROM d0_order o
   GROUP BY month
   ORDER BY total DESC
   LIMIT 200

Q: Agentlarning paketlarini ko'rsat
A: SELECT a.FIO AS agent, p.NAME AS paket
   FROM d0_agent_paket p
   JOIN d0_agent a ON p.AGENT_ID = a.AGENT_ID
   LIMIT 200

Q: Bu mijozning rasmi bormi?
A: SELECT c.NAME AS client, COUNT(ph.URL) AS photos
   FROM d0_client c
   LEFT JOIN d0_client_photo ph ON ph.CLIENT_ID = c.CLIENT_ID
   GROUP BY c.NAME
   LIMIT 200
