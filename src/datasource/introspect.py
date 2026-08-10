"""Read a live database's shape and render it for the agents.

> **Introspection queries `information_schema` on purpose.**
> `sql_guard` rejects `information_schema` in *generated* SQL, because a user
> asking "what tables do you have" must not get an answer. That rule is about
> model output. This is our own trusted code reading the schema so the SQL agent
> knows what exists -- it never goes through `sql_guard.validate()` and must not
> be "fixed" to comply with it.
>
> `information_schema` is also permission-filtered, so a restricted account only
> ever sees the tables it can actually read, and the prompt automatically matches
> what the account can reach.

Two MySQL specifics shape this module:

- **Enum values live in the type text.** There is no separate catalog; the
  members are spelled out inside `COLUMN_TYPE` as `enum('pending','paid')` and
  have to be parsed back out. Without them the model invents status strings.
- **Schema *is* the database.** Every table shares one namespace, so table names
  are never qualified -- a `dbt_ambqarshi.` prefix on all 319 catalog lines would
  be pure noise.
"""

from __future__ import annotations

import re

from src.datasource import service
from src.datasource.schemas import Column, ForeignKey, Table

_ENUM_MEMBER_RE = re.compile(r"'((?:[^']|'')*)'")

# How many tables to probe per round trip. Bounded so the statement stays a
# sane length on a schema with thousands of tables.
_PROBE_CHUNK = 200

_COLUMNS_SQL = """
    SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.ORDINAL_POSITION,
           c.DATA_TYPE, c.COLUMN_TYPE, c.IS_NULLABLE,
           c.CHARACTER_MAXIMUM_LENGTH, c.NUMERIC_PRECISION, c.NUMERIC_SCALE,
           c.COLUMN_COMMENT, t.TABLE_COMMENT
    FROM information_schema.COLUMNS c
    JOIN information_schema.TABLES t
      ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
    WHERE c.TABLE_SCHEMA = %s
      AND t.TABLE_TYPE IN ('BASE TABLE', 'VIEW')
    ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION
"""

# InnoDB writes its own housekeeping into TABLE_COMMENT when there is no real
# one. It says nothing about the data and would be repeated on every line.
_NOISE_COMMENTS = frozenset({"VIEW", "InnoDB free"})

_KEYS_SQL = """
    SELECT TABLE_NAME, COLUMN_NAME, CONSTRAINT_NAME, ORDINAL_POSITION,
           REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
    FROM information_schema.KEY_COLUMN_USAGE
    WHERE TABLE_SCHEMA = %s
    ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION
"""


def list_tables(dsn: str) -> list[Table]:
    """Every table and view the connecting account can read."""
    database = service.database_name(dsn)
    conn = service.connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(_COLUMNS_SQL, (database,))
            columns = cur.fetchall()
            cur.execute(_KEYS_SQL, (database,))
            keys = cur.fetchall()
    finally:
        conn.close()
    return build_tables(columns, keys)


def non_empty(dsn: str, names: list[str]) -> set[str]:
    """Which of these tables actually hold a row.

    An empty table is a trap, not a neutral extra. Two thirds of a real schema
    can be tables that were never populated -- lookup tables the installer
    created and nobody filled -- and they are exactly the ones a model reaches
    for, because their names read like the answer ("client_type", "category").
    Inner-joining one guarantees zero rows, and the user is told there is no
    data when the data was there all along.

    One round trip for the whole schema: `EXISTS` stops at the first row, so
    this is a few hundred index probes, not a count.
    """
    safe = [n for n in names if "`" not in n]  # our own catalog, checked anyway
    if not safe:
        return set()

    found: set[str] = set()
    conn = service.connect(dsn)
    try:
        with conn.cursor() as cur:
            for start in range(0, len(safe), _PROBE_CHUNK):
                chunk = safe[start : start + _PROBE_CHUNK]
                sql = " UNION ALL ".join(
                    f"SELECT {_literal(name)} AS t, "
                    f"EXISTS(SELECT 1 FROM `{name}` LIMIT 1) AS has_rows"
                    for name in chunk
                )
                cur.execute(sql)
                found.update(row["t"] for row in cur.fetchall() if row["has_rows"])
    finally:
        conn.close()
    return found


def _literal(name: str) -> str:
    return "'" + name.replace("\\", "\\\\").replace("'", "''") + "'"


def enum_members(column_type: str) -> tuple[str, ...]:
    """Pull the members out of `enum('a','b')` / `set('a','b')`.

    MySQL keeps them only in the column's type text, so this is the only place
    the values exist to be read.
    """
    lowered = (column_type or "").lower()
    if not lowered.startswith(("enum(", "set(")):
        return ()
    inner = column_type[column_type.index("(") + 1 : column_type.rindex(")")]
    return tuple(m.group(1).replace("''", "'") for m in _ENUM_MEMBER_RE.finditer(inner))


def _type_of(row: dict) -> str:
    data_type = (row["DATA_TYPE"] or "").lower()
    column_type = row["COLUMN_TYPE"] or data_type
    if data_type in ("enum", "set"):
        return data_type
    if data_type in ("decimal", "numeric") and row["NUMERIC_PRECISION"] is not None:
        return f"decimal({row['NUMERIC_PRECISION']},{row['NUMERIC_SCALE'] or 0})"
    if data_type in ("varchar", "char") and row["CHARACTER_MAXIMUM_LENGTH"]:
        return f"{data_type}({row['CHARACTER_MAXIMUM_LENGTH']})"
    # Drop display widths, which tell the model nothing -- `int(11)` is just an
    # integer -- but keep attributes that do, like `unsigned`.
    return re.sub(r"\(\d+(,\d+)?\)", "", column_type).strip()


def _comment(value: object) -> str:
    """A comment worth showing a model, or "".

    Whitespace-collapsed because a comment written across lines would otherwise
    break the one-line-per-table shape of the catalog.
    """
    text = " ".join(str(value or "").split())
    return "" if text in _NOISE_COMMENTS or text.startswith("InnoDB free") else text


def build_tables(column_rows, key_rows) -> list[Table]:
    """Pure assembly step -- separated from I/O so it can be tested offline."""
    tables: dict[str, Table] = {}
    for row in column_rows:
        key = f"{row['TABLE_SCHEMA']}.{row['TABLE_NAME']}"
        table = tables.setdefault(
            key,
            # MySQL's schema *is* the database, so every table shares one and a
            # `dbt_ambqarshi.` prefix on all 319 catalog lines is pure noise --
            # and, worse, a name the router echoes back that then fails to match.
            Table(
                row["TABLE_SCHEMA"],
                row["TABLE_NAME"],
                qualify=False,
                comment=_comment(row.get("TABLE_COMMENT")),
            ),
        )
        table.columns.append(
            Column(
                name=row["COLUMN_NAME"],
                type_name=_type_of(row),
                nullable=row["IS_NULLABLE"] == "YES",
                enum_values=enum_members(row["COLUMN_TYPE"]),
                comment=_comment(row.get("COLUMN_COMMENT")),
            )
        )

    grouped: dict[tuple[str, str], dict] = {}
    for row in key_rows:
        key = (row["TABLE_NAME"], row["CONSTRAINT_NAME"])
        entry = grouped.setdefault(key, {"cols": [], "ref_table": "", "ref_cols": []})
        if row["COLUMN_NAME"] not in entry["cols"]:
            entry["cols"].append(row["COLUMN_NAME"])
        if row["REFERENCED_TABLE_NAME"]:
            entry["ref_table"] = row["REFERENCED_TABLE_NAME"]
            if row["REFERENCED_COLUMN_NAME"] not in entry["ref_cols"]:
                entry["ref_cols"].append(row["REFERENCED_COLUMN_NAME"])

    by_name = {t.name: t for t in tables.values()}
    for (table_name, constraint), entry in grouped.items():
        table = by_name.get(table_name)
        if table is None:
            continue
        if constraint == "PRIMARY":
            table.primary_key = entry["cols"]
        elif entry["ref_table"]:
            table.foreign_keys.append(
                ForeignKey(
                    columns=entry["cols"],
                    ref_table=entry["ref_table"],
                    ref_columns=entry["ref_cols"],
                )
            )

    return sorted(tables.values(), key=lambda t: t.name)


def render_catalog(tables: list[Table], max_columns: int = 0) -> str:
    """One line per table: names only, no types.

    This is what the table router sees, and it is the one block that scales with
    the size of the database, so it decides whether a real schema is affordable.
    For the 319-table database this was built against it renders to roughly 9k
    tokens against about 50k for full DDL -- small enough to sit in a cached
    prefix, which is what makes the per-message cost a cache read rather than a
    fresh 9k.

    `max_columns` truncates very wide tables (`+12 more`). The discriminating
    columns are almost always the leading ones -- keys, names, dates -- so this
    costs little routing signal and bounds a 200-column audit table.
    """
    lines = []
    for table in tables:
        names = [c.name for c in table.columns]
        if max_columns and len(names) > max_columns:
            shown = [*names[:max_columns], f"+{len(names) - max_columns} more"]
        else:
            shown = names
        # The table comment goes first, before the column names. It is the only
        # part of the catalog that can carry the words the question is actually
        # asked in -- `d0_order` shares nothing with "savdo", and a comment
        # saying so is what makes the line findable at all.
        note = f" -- {table.comment}" if table.comment else ""
        lines.append(f"{table.display}({', '.join(shown)}){note}")
    return "\n".join(lines)


def expand_with_foreign_keys(
    all_tables: list[Table], chosen: list[Table], limit: int
) -> list[Table]:
    """Add tables one foreign-key hop from the chosen set, up to `limit`.

    The router names the tables holding the answer; it routinely omits the one
    in the middle of the join, or the lookup table a label lives in. Following
    the declared keys recovers those without another model call. Expansion stops
    at one hop -- two would pull in most of a normal schema.

    Worth knowing: many MySQL schemas declare almost no foreign keys, so this
    safety net can be nearly empty. Where that is true the router has to be right
    on its own.
    """
    by_name = {t.name: t for t in all_tables}
    picked = {t.key: t for t in chosen}
    order = list(chosen)

    for table in chosen:
        if len(order) >= limit:
            break
        neighbours = [fk.ref_table for fk in table.foreign_keys]
        # Tables pointing *at* this one matter as much as the ones it points to:
        # a join table usually holds both keys and is named by neither side.
        neighbours += [
            other.name
            for other in all_tables
            if any(fk.ref_table == table.name for fk in other.foreign_keys)
        ]
        for name in neighbours:
            neighbour = by_name.get(name)
            if neighbour is None or neighbour.key in picked:
                continue
            picked[neighbour.key] = neighbour
            order.append(neighbour)
            if len(order) >= limit:
                break

    return order[:limit]


def render(tables: list[Table], examples: str = "") -> str:
    """Full DDL for the routed tables -- what the SQL agent is shown."""
    if not tables:
        return "### Tables\n\n(no readable tables)\n"

    out: list[str] = ["### Tables", ""]
    for table in tables:
        width = max((len(c.name) for c in table.columns), default=0) + 2
        if table.comment:
            out.append(f"-- {table.comment}")
        out.append(f"{table.display}(")
        for column in table.columns:
            line = f"  {column.name.ljust(width)}{column.type_name}"
            if not column.nullable:
                line += " not null"
            # A comment says what a name cannot: that `balans` is a debt and a
            # negative one means they owe us. Enum members and the comment both
            # fit on the line, comment last because it is the longer of the two.
            if column.enum_values:
                line += f"   -- one of: {', '.join(column.enum_values)}"
            if column.comment:
                line += f"{'' if column.enum_values else '   --'} {column.comment}"
            out.append(line)
        if table.primary_key:
            out.append(f"  PRIMARY KEY ({', '.join(table.primary_key)})")
        out.extend(f"  {fk.render()}" for fk in table.foreign_keys)
        out.append(")")
        out.append("")

    if examples.strip():
        out.extend(["### Examples", "", examples.strip(), ""])

    return "\n".join(out)
