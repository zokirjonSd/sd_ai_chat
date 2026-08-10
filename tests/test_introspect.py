"""Schema assembly and rendering. No database — the rows are handed in directly."""

from __future__ import annotations

import pytest

from src.datasource.introspect import build_tables, enum_members, render


def col(
    table,
    name,
    pos,
    data_type,
    column_type=None,
    nullable="NO",
    maxlen=None,
    prec=None,
    scale=None,
    schema="shop",
    comment="",
    table_comment="",
):
    return {
        "TABLE_SCHEMA": schema,
        "TABLE_NAME": table,
        "COLUMN_NAME": name,
        "ORDINAL_POSITION": pos,
        "DATA_TYPE": data_type,
        "COLUMN_TYPE": column_type or data_type,
        "IS_NULLABLE": nullable,
        "COLUMN_COMMENT": comment,
        "TABLE_COMMENT": table_comment,
        "CHARACTER_MAXIMUM_LENGTH": maxlen,
        "NUMERIC_PRECISION": prec,
        "NUMERIC_SCALE": scale,
    }


def key(table, column, constraint, pos=1, ref_table=None, ref_column=None):
    return {
        "TABLE_NAME": table,
        "COLUMN_NAME": column,
        "CONSTRAINT_NAME": constraint,
        "ORDINAL_POSITION": pos,
        "REFERENCED_TABLE_NAME": ref_table,
        "REFERENCED_COLUMN_NAME": ref_column,
    }


class TestEnumMembers:
    """MySQL keeps enum values only in the column's type text."""

    @pytest.mark.parametrize(
        ("column_type", "expected"),
        [
            ("enum('pending','paid','shipped')", ("pending", "paid", "shipped")),
            ("set('a','b')", ("a", "b")),
            ("enum('O''Brien','x')", ("O'Brien", "x")),
            ("varchar(20)", ()),
            ("int", ()),
            ("", ()),
        ],
    )
    def test_parses(self, column_type, expected):
        assert enum_members(column_type) == expected


class TestAssembly:
    def setup_method(self):
        self.columns = [
            col("orders", "id", 1, "int", "int(11) unsigned"),
            col("orders", "status", 2, "enum", "enum('pending','paid')"),
            col("orders", "total", 3, "decimal", "decimal(12,2)", prec=12, scale=2),
            col("orders", "note", 4, "varchar", "varchar(80)", nullable="YES", maxlen=80),
            col("customers", "id", 1, "int", "int(11)"),
        ]
        self.keys = [
            key("orders", "id", "PRIMARY"),
            key("orders", "customer_id", "fk_cust", ref_table="customers", ref_column="id"),
            key("customers", "id", "PRIMARY"),
        ]
        self.tables = {t.name: t for t in build_tables(self.columns, self.keys)}

    def test_groups_by_table(self):
        assert set(self.tables) == {"orders", "customers"}

    def test_enum_values_are_recovered(self):
        status = next(c for c in self.tables["orders"].columns if c.name == "status")
        assert status.enum_values == ("pending", "paid")

    def test_display_width_is_dropped_but_unsigned_kept(self):
        """`int(11)` says nothing; `unsigned` changes the value range."""
        types = {c.name: c.type_name for c in self.tables["orders"].columns}
        assert types["id"] == "int unsigned"

    def test_decimal_and_varchar_keep_their_size(self):
        types = {c.name: c.type_name for c in self.tables["orders"].columns}
        assert types["total"] == "decimal(12,2)"
        assert types["note"] == "varchar(80)"

    def test_primary_and_foreign_keys(self):
        orders = self.tables["orders"]
        assert orders.primary_key == ["id"]
        assert orders.foreign_keys[0].render() == "FOREIGN KEY (customer_id) -> customers(id)"

    def test_render_shape(self):
        text = render(list(self.tables.values()))
        assert "### Tables" in text
        assert "-- one of: pending, paid" in text
        assert "PRIMARY KEY (id)" in text


class TestComments:
    """`COMMENT` is the only place the schema can carry the words the question
    is asked in.

    `d0_order` shares nothing with "savdo", so a question in Uzbek matches
    nothing in an English schema -- measured at 0 of 6 real questions. A comment
    saying what the table holds is what makes the line findable, and it helps
    every layer at once: the router reads the catalog, the SQL agent reads the
    DDL.
    """

    def test_a_table_comment_reaches_the_catalog(self):
        from src.datasource.introspect import render_catalog

        tables = build_tables(
            [col("d0_order", "SUMMA", 1, "int", table_comment="buyurtmalar, savdo, sotuv")], []
        )
        assert render_catalog(tables) == "d0_order(SUMMA) -- buyurtmalar, savdo, sotuv"

    def test_a_column_comment_reaches_the_ddl(self):
        tables = build_tables(
            [col("d0_client", "BALANS", 1, "int", comment="qarz; manfiy = bizga qarzdor")], []
        )
        assert "qarz; manfiy = bizga qarzdor" in render(tables)

    def test_a_comment_and_an_enum_both_survive(self):
        tables = build_tables(
            [col("t", "STATUS", 1, "enum", "enum('P','N')", comment="to'lov holati")], []
        )
        rendered = render(tables)
        assert "one of: P, N" in rendered
        assert "to'lov holati" in rendered

    def test_innodb_housekeeping_is_not_a_comment(self):
        """MySQL writes its own bookkeeping there when nobody wrote a comment."""
        from src.datasource.introspect import render_catalog

        tables = build_tables([col("t", "ID", 1, "int", table_comment="InnoDB free: 4096 kB")], [])
        assert render_catalog(tables) == "t(ID)"

    def test_a_view_is_not_described_as_VIEW(self):
        from src.datasource.introspect import render_catalog

        tables = build_tables([col("v", "ID", 1, "int", table_comment="VIEW")], [])
        assert render_catalog(tables) == "v(ID)"

    def test_a_comment_written_across_lines_cannot_break_the_catalog(self):
        """One line per table is what makes the catalog affordable to send."""
        from src.datasource.introspect import render_catalog

        tables = build_tables(
            [col("t", "ID", 1, "int", table_comment="mijozlar\n  va firmalar")], []
        )
        assert render_catalog(tables) == "t(ID) -- mijozlar va firmalar"

    def test_a_schema_with_no_comments_renders_as_before(self):
        from src.datasource.introspect import render_catalog

        tables = build_tables([col("t", "ID", 1, "int")], [])
        assert render_catalog(tables) == "t(ID)"
        assert "--" not in render(tables)
