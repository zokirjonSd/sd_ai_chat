"""Ranking short texts by the rare words they share. No model, no embeddings.

Used twice: to pick the worked examples closest to a question, and to pick the
tables a question is about. Both are the same problem -- which of these lines
is this question talking about -- and both are solved here rather than by a
retriever, because the measurements said a retriever adds nothing:

    word overlap, English schema            0 of 6
    word overlap, tables described          6 of 6
    multilingual embedding, 0.22 GB         3 of 6
    multilingual embedding, 1.0 GB          4 of 6
    multilingual embedding, 2.24 GB         6 of 6

The variable was never the retriever. `d0_order` and "savdo" share nothing, and
nothing smaller than the largest model bridges that. Once each table carries a
line of words a question might use, counting shared words matches a 2 GB model.

Two rules make the counting work:

- **Weight by rarity.** A word in every candidate distinguishes nothing; a word
  in one distinguishes completely. `1 / (candidates containing it)` says that
  without a stop-word list, which would only ever be right for one language.
- **Match on the first few letters.** Uzbek and Russian are agglutinative:
  `agent`, `agentlar` and `agentlarning` are one word wearing three endings, and
  matching whole words scores them as three unrelated ones.
"""

from __future__ import annotations

import re
from collections import Counter

# Unicode-aware on purpose: `[a-z]+` finds no words at all in the questions this
# app actually gets.
_WORD_RE = re.compile(r"\w+")

# Two letters or fewer is a preposition or a suffix in every language here.
_MIN_WORD = 3

# The stem length. Blunt, but it needs no dictionary and behaves the same in
# every language -- and "agent paketlari" retrieving nothing while its example
# sat in the file is what it fixes.
_STEM = 5


def words(text: str) -> set[str]:
    """The matchable stems in a piece of text."""
    return {w[:_STEM] for w in _WORD_RE.findall((text or "").lower()) if len(w) >= _MIN_WORD}


def weights(vocabularies: list[set[str]]) -> Counter[str]:
    """How many candidates each word appears in."""
    frequency: Counter[str] = Counter()
    for vocabulary in vocabularies:
        frequency.update(vocabulary)
    return frequency


def rank(asked: set[str], vocabularies: list[set[str]]) -> list[tuple[float, int]]:
    """`(score, index)` for every candidate sharing a word, best first.

    Candidates sharing nothing are left out rather than scored zero: "nothing
    matched" and "matched badly" call for different handling upstream.
    """
    if not asked or not vocabularies:
        return []
    frequency = weights(vocabularies)
    scored = [
        (-sum(1 / frequency[w] for w in shared), index)
        for index, vocabulary in enumerate(vocabularies)
        if (shared := asked & vocabulary)
    ]
    scored.sort()
    return [(-score, index) for score, index in scored]


def coverage(asked: set[str], chosen: list[set[str]], vocabularies: list[set[str]]) -> float:
    """How much of the *nameable* part of the question the chosen set explains.

    Only words that appear somewhere in the candidates count. "Eng ko'p
    buyurtma bergan mijozlar kimlar?" is five stems, three of which -- eng,
    bergan, kimlar -- name nothing in any schema and never will: they are how a
    question is phrased, not what it is about. Counting them would put every
    real question below any useful threshold, which is exactly what it did.

    Weighted like the ranking, so a question whose only nameable word is one
    half the database shares still scores low -- the case where a guess should
    not be trusted.
    """
    frequency = weights(vocabularies)
    nameable = {w for w in asked if w in frequency}
    if not nameable:
        return 0.0
    total = sum(1 / frequency[w] for w in nameable)
    explained = nameable & set().union(*chosen) if chosen else set()
    return sum(1 / frequency[w] for w in explained) / total
