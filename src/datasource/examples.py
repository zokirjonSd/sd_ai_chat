"""Worked question -> SQL pairs for *this* database, retrieved per question.

The sibling of `notes.py`, and the same idea taken one step further. A note
states a fact ("orders join on CLIENT_ID"); an example *shows* it, written out
as the query someone would have to write. Every text-to-SQL project that works
well on a specific database does this -- it is the one technique Vanna, DB-GPT
and WrenAI all agree on -- because the largest source of wrong SQL is the wrong
join path, and a join path is far better taught by a worked example than by a
sentence describing it.

Two things keep it honest:

- **Every example is run through `sql_guard.validate()` before it is kept.** An
  example lives in a prompt, so a bad one teaches the model the wrong thing on
  every later request. A pair whose SQL would not survive the real validator is
  dropped and logged rather than shown.
- **Only the pairs that share vocabulary with the question are sent**, ranked by
  how *rare* the shared words are. Sending all of them would be a second catalog
  in the prompt, and words that appear in every example -- "show", "how many" --
  distinguish nothing, so they are weighted down automatically rather than kept
  in a stop-word list that would only ever be right for one language.

Like the notes, this goes in the **user turn**, never the system prompt: the
cached prefix must stay byte-stable, and editing the file must not re-bill it.
"""

from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from pathlib import Path

from src.datasource import sql_guard
from src.datasource.config import datasource_settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_cache: tuple[float, list[tuple[str, str]]] | None = None  # (mtime, pairs)

_PAIR_RE = re.compile(r"^Q:\s*(?P<q>.+?)\n\s*A:\s*(?P<a>.+?)(?=\n\s*Q:|\Z)", re.S | re.M)
# Unicode-aware on purpose: the questions people actually ask here are Uzbek and
# Russian, and `[a-z]+` would score every one of them as having no words at all.
_WORD_RE = re.compile(r"\w+")
# Two letters or fewer is a preposition or a suffix in every language this app
# sees, and matching on them produces noise rather than a neighbour.
_MIN_WORD = 3

# Words are matched on their first few letters, not whole. Uzbek and Russian
# are agglutinative: "agent", "agentlar", "agentlarning" are one word wearing
# three endings, and exact matching scores them as three unrelated ones -- which
# it did, and "agent paketlari" retrieved nothing while an example about exactly
# that sat in the file. Truncation is a blunt stemmer, but it is the one that
# needs no dictionary and works the same in every language here.
_STEM = 5


def parse_pairs(text: str) -> list[tuple[str, str]]:
    """Pull `Q:` / `A:` pairs out of a block of text.

    Prose around the pairs is ignored, so the file can carry headings and
    explanation for the human editing it.
    """
    pairs = []
    for match in _PAIR_RE.finditer(text.strip()):
        question = " ".join(match.group("q").split())
        answer = sql_guard.strip_fences(match.group("a").strip())
        if question and answer:
            pairs.append((question, answer))
    return pairs


def keep_valid(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Discard any example whose SQL would not survive the real validator."""
    kept = []
    for question, sql in pairs:
        try:
            safe = sql_guard.validate(sql, max_rows=datasource_settings.MAX_ROWS)
        except sql_guard.UnsafeSQLError as exc:
            log.info("discarded example %r: %s", question, exc)
            continue
        kept.append((question, safe.sql))
    return kept


def format_examples(pairs: list[tuple[str, str]]) -> str:
    return "\n\n".join(f"Q: {q}\nA: {sql}" for q, sql in pairs)


def pairs() -> list[tuple[str, str]]:
    """Every valid example on disk, re-read when the file changes.

    An edit applies to the next question, with no restart -- the same contract
    as `notes.py`, because the two files are edited in the same sitting.
    """
    global _cache

    path = Path(datasource_settings.EXAMPLES_PATH)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []

    with _lock:
        if _cache is not None and _cache[0] == mtime:
            return _cache[1]

    try:
        body = path.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - unreadable but present
        log.warning("could not read %s: %s", path, exc)
        return []

    found = keep_valid(parse_pairs(body[: datasource_settings.EXAMPLES_MAX_CHARS]))
    with _lock:
        _cache = (mtime, found)
    log.info("loaded %d worked example(s) from %s", len(found), path)
    return found


def _words(text: str) -> set[str]:
    return {w[:_STEM] for w in _WORD_RE.findall(text.lower()) if len(w) >= _MIN_WORD}


def rank(question: str, candidates: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Examples sharing vocabulary with the question, closest first.

    Each shared word is worth `1 / (how many examples contain it)`. A word in
    every example -- "show", "many", the name of the company -- is worth almost
    nothing; a word in one is worth all of it. That is the whole of the
    retrieval, and it needs no embeddings, no model call and no vector store.

    Examples sharing nothing are left out entirely. Three unrelated queries
    teach the model nothing it did not already know and cost tokens to say so.
    """
    asked = _words(question)
    if not asked or not candidates:
        return []

    vocabularies = [_words(q) for q, _ in candidates]
    frequency: Counter[str] = Counter()
    for words in vocabularies:
        frequency.update(words)

    scored = []
    for index, (pair, words) in enumerate(zip(candidates, vocabularies, strict=True)):
        shared = asked & words
        if not shared:
            continue
        # `index` only breaks ties, and keeps the order stable and file-ordered
        # rather than arbitrary.
        scored.append((-sum(1 / frequency[w] for w in shared), index, pair))

    scored.sort()
    return [pair for _, _, pair in scored]


def block(question: str) -> str:
    """The closest examples wrapped for a prompt, or "" -- safe to concatenate."""
    chosen = rank(question, pairs())[: datasource_settings.EXAMPLES_TOP_K]
    if not chosen:
        return ""
    return f"<worked_examples>\n{format_examples(chosen)}\n</worked_examples>\n\n"


def invalidate() -> None:
    """Forget the cached copy. For tests, and for an explicit reload."""
    global _cache
    with _lock:
        _cache = None
