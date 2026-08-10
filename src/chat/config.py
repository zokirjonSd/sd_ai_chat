"""Chat pipeline settings. Env prefix: CHAT_"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class ChatConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHAT_", env_file=".env", extra="ignore")

    # One JSON line per answered question: what was asked, where it routed, the
    # SQL, how many rows, and how long each stage took.
    #
    # This is the highest-value thing in docs/optimization.md and the reason is
    # blunt: without it every prompt change is a guess, and the ones that make
    # things worse are invisible. It is also the raw material for the two things
    # that come next -- a golden question set, and knowing whether people really
    # do ask the same questions twice.
    #
    # Set to "" to turn it off.
    JOURNAL_PATH: str = "data/questions.jsonl"

    # How much of the answer is kept. The sentence, not the table: the table is
    # business data, and a log is not where it belongs.
    JOURNAL_ANSWER_CHARS: int = 200


chat_settings = ChatConfig()
