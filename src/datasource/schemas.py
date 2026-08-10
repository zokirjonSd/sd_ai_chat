"""Datasource value objects: a validated query, and the shape of a schema."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SafeQuery:
    """SQL that has passed `sql_guard.validate()` and is safe to execute as-is."""

    sql: str
    truncated_to: int


@dataclass(frozen=True)
class Column:
    name: str
    type_name: str
    nullable: bool
    enum_values: tuple[str, ...] = ()
    # `COMMENT 'current debt; negative = owes us'`, as MySQL stores it. The
    # cheapest accuracy there is: a dozen words on an ambiguous column removes
    # exactly the guesses that produce confident wrong answers -- and it is the
    # only place the schema can carry the words the question is asked in.
    comment: str = ""


@dataclass
class ForeignKey:
    columns: list[str] = field(default_factory=list)
    ref_table: str = ""
    ref_columns: list[str] = field(default_factory=list)

    def render(self) -> str:
        cols = ", ".join(self.columns)
        # Only claim a column-level mapping when it is unambiguous. For composite
        # keys information_schema does not give a reliable pairing, and inventing
        # one would teach the model a join that does not exist.
        if len(self.columns) == 1 and len(self.ref_columns) == 1:
            return f"FOREIGN KEY ({cols}) -> {self.ref_table}({self.ref_columns[0]})"
        return f"FOREIGN KEY ({cols}) -> {self.ref_table}"


@dataclass
class Table:
    schema: str
    name: str
    columns: list[Column] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    comment: str = ""  # `ALTER TABLE ... COMMENT 'mijozlar, xaridorlar'`
    # Whether the schema is worth showing the model. PostgreSQL has many schemas
    # in one database, so anything outside `public` needs qualifying. MySQL's
    # schema *is* the database, so every table shares one and qualifying every
    # name would add a noisy prefix to all 319 lines of the catalog.
    qualify: bool = True

    @property
    def key(self) -> str:
        return f"{self.schema}.{self.name}"

    @property
    def display(self) -> str:
        return self.key if self.qualify else self.name
