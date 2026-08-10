"""Agent tuning. Env prefix: AGENTS_"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentsConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENTS_", env_file=".env", extra="ignore")

    # Reasoning depth per agent, mapped to each provider's own control.
    GUARD_EFFORT: str = "low"
    ROUTER_EFFORT: str = "low"
    SQL_EFFORT: str = "medium"
    RESPONDER_EFFORT: str = "low"

    # The whole conversation is kept. What is *sent* is bounded by size rather
    # than by a turn count, because a turn count is an arbitrary number that
    # cuts off a reference to something said earlier for no reason a user can
    # see. These budgets are generous: a normal chat never reaches them, and a
    # very long one degrades by dropping its oldest turns instead of breaking.
    # How much of each past reply the guard is reminded of.
    ANSWER_RECALL_CHARS: int = 300
    HISTORY_CHARS: int = 6000  # ~1.5k tokens of prior questions, ~60+ turns
    SQL_HISTORY_CHARS: int = 4000  # past SQL is bulkier, so a tighter budget

    # A backstop against a session that is never closed. Far above any real
    # conversation; it exists so memory cannot grow without limit.
    MAX_TURNS: int = 500

    # Ceiling on tables described to the SQL agent after foreign-key expansion.
    # Each one costs context and widens the space of wrong joins.
    MAX_ROUTED_TABLES: int = 12

    # Route without a model when the question's own words already name the
    # tables. Only possible because every table carries a line of words -- see
    # DESCRIBE_SCHEMA below. Refuses readily: a wrong route is the most
    # expensive mistake here, so anything short of ROUTE_MIN_COVERAGE falls
    # through to the model, which is what ran before.
    ROUTE_BY_WORDS: bool = True
    # How much of the question's distinctive vocabulary the chosen tables must
    # explain. High on purpose -- this is a shortcut, not a replacement.
    ROUTE_MIN_COVERAGE: float = 0.75
    # Everything scoring within this much of the winner comes too. "Which
    # clients ordered most" is two tables and one of them answers nothing.
    ROUTE_NEAR_RATIO: float = 0.45
    # The best table must be picked out by a word few tables share. A word worth
    # less than this is in three or more of them and decides nothing.
    ROUTE_MIN_SCORE: float = 0.5

    # One line of plain words per table, written once per schema and cached to
    # disk. The schema is English and the questions are not, so `d0_order` and
    # "savdo" share nothing a retriever can use -- measured at 0 of 6 real
    # questions, and 6 of 6 once the words were there. Set DESCRIBE_SCHEMA to
    # False to skip the one call and leave routing as it was.
    DESCRIBE_SCHEMA: bool = True
    DESCRIPTION_LANGUAGE: str = "Uzbek"
    DESCRIPTION_MAX_CHARS: int = 120

    # How many result rows the answering agent is shown when the table is drawn
    # in code. It only has to write the sentence around the table, and a sample
    # is enough to do that: sending all 200 rows cost ~5,600 input tokens and
    # ~4,000 output re-typing them, which was both the largest bill and the
    # slowest step -- output is generated token by token. See docs/optimization.md.
    RESPONDER_SAMPLE_ROWS: int = 10


agents_settings = AgentsConfig()
