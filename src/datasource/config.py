"""The database this app talks to, and the limits on how it is queried.

Env prefix: DB_

The connection is **operator configuration, not user input**. Everyone who opens
the chat is asking about the same database; asking each of them for a host and a
password would be asking the wrong person for something they do not know.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class DatasourceConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DB_", env_file=".env", extra="ignore")

    # --- Connection ---------------------------------------------------------
    # Point USER at an account holding SELECT and nothing else. That grant is
    # the one layer of defence an attacker cannot argue with.
    HOST: str = "127.0.0.1"
    PORT: int = 3306
    NAME: str = ""
    USER: str = "root"
    PASSWORD: str = ""

    # Tables the assistant may never read, comma-separated. Use it for anything
    # holding credentials, tokens, or personal data the chat has no business
    # seeing -- it is enforced before the schema ever reaches a model.
    EXCLUDE_TABLES: str = ""

    # --- Query limits -------------------------------------------------------
    # Hard row cap forced into every generated query.
    MAX_ROWS: int = 200

    # Human-written facts about this particular database -- the things the
    # schema cannot say. See src/datasource/notes.py.
    NOTES_PATH: str = "data/notes.md"
    NOTES_MAX_CHARS: int = 4000

    # Worked question -> SQL pairs for this database. A note states a join; an
    # example shows it. See src/datasource/examples.py.
    EXAMPLES_PATH: str = "data/examples.md"
    EXAMPLES_MAX_CHARS: int = 20000
    # How many are sent with one question. Enough to show a join style and a
    # date filter; small enough that the prompt stays about the question.
    EXAMPLES_TOP_K: int = 3

    # Where the generated table descriptions live. Plain text, editable: a
    # wrong line is corrected by editing it, and corrections survive a
    # regeneration. See src/datasource/descriptions.py.
    DESCRIPTIONS_PATH: str = "data/table_notes.md"

    # SQL that already answered a question, so an exact repeat skips both the
    # router and the SQL agent -- 4 model calls become 2. Matched on the guard's
    # cleaned question, exactly, never fuzzily. Set MEMORY_MAX to 0 to switch it
    # off. See src/datasource/memory.py.
    MEMORY_PATH: str = "data/query_memory.jsonl"
    MEMORY_MAX: int = 500

    # Before filtering on a name, the SQL agent may ask what that name actually
    # looks like in the column -- "Pryamoy pradaja" against `Прямой прадажа`.
    # The query is built in code from a routed table only; see datasource/lookup.py.
    # Set LOOKUP_MAX_VALUES to 0 to switch the whole mechanism off.
    LOOKUP_MAX_VALUES: int = 20
    LOOKUP_MAX_CHARS: int = 64

    STATEMENT_TIMEOUT_MS: int = 5000
    CONNECT_TIMEOUT_S: int = 8

    # Columns listed per table in the router catalog. 0 = all. Bounds what a
    # wide audit table can do to the cached prefix.
    CATALOG_MAX_COLUMNS: int = 16

    # How long the schema snapshot may be held before it is re-read. A migration
    # on the other side is invisible until this expires -- or until a query fails
    # on a missing table, which refreshes immediately.
    SCHEMA_TTL_S: int = 600

    @property
    def configured(self) -> bool:
        return bool(self.NAME)

    @property
    def excluded(self) -> set[str]:
        return {t.strip() for t in self.EXCLUDE_TABLES.split(",") if t.strip()}


datasource_settings = DatasourceConfig()
