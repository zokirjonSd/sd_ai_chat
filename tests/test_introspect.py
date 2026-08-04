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
):
    return {
        "TABLE_SCHEMA": schema,
        "TABLE_NAME": table,
        "COLUMN_NAME": name,
        "ORDINAL_POSITION": pos,
        "DATA_TYPE": data_type,
        "COLUMN_TYPE": column_type or data_type,
        "IS_NULLABLE": nullable,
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
