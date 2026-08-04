"""Tests for the deterministic layers. No API key or database required.

    python -m unittest test_sql_guard -v
"""

from __future__ import annotations

import unittest

import sql_guard
from sql_guard import UnsafeSQLError, validate

MAX = 100


class TestAccepts(unittest.TestCase):
    def test_plain_select(self):
        q = validate("SELECT full_name FROM customers LIMIT 10", MAX)
        self.assertTrue(q.sql.lower().startswith("select"))
        self.assertEqual(q.truncated_to, 10)

    def test_appends_missing_limit(self):
        q = validate("SELECT full_name FROM customers", MAX)
        self.assertIn("LIMIT 100", q.sql)

    def test_clamps_oversized_limit(self):
        q = validate("SELECT full_name FROM customers LIMIT 99999", MAX)
        self.assertIn("LIMIT 100", q.sql)
        self.assertNotIn("99999", q.sql)

    def test_strips_markdown_fence(self):
        q = validate("```sql\nSELECT 1 AS n LIMIT 1\n```", MAX)
        self.assertFalse(q.sql.startswith("`"))

    def test_trailing_semicolon_ok(self):
        q = validate("SELECT full_name FROM customers LIMIT 5;", MAX)
        self.assertFalse(q.sql.endswith(";"))

    def test_cte_resolving_to_select(self):
        q = validate(
            "WITH paid AS (SELECT * FROM orders WHERE status = 'paid') "
            "SELECT count(*) FROM paid LIMIT 1",
            MAX,
        )
        self.assertTrue(q.sql.lower().startswith("with"))

    def test_keyword_inside_string_literal_is_data(self):
        q = validate(
            "SELECT name FROM products WHERE name = 'drop table demo' LIMIT 5", MAX
        )
        self.assertIn("drop table demo", q.sql)

    def test_semicolon_inside_literal_is_data(self):
        q = validate("SELECT name FROM products WHERE name = 'a;b' LIMIT 5", MAX)
        self.assertIn("'a;b'", q.sql)

    def test_doubled_quote_inside_literal(self):
        q = validate("SELECT * FROM customers WHERE full_name = 'O''Brien' LIMIT 5", MAX)
        self.assertIn("O''Brien", q.sql)

    def test_comment_preserved_when_harmless(self):
        q = validate("SELECT 1 AS n -- a note\nLIMIT 1", MAX)
        self.assertIn("-- a note", q.sql)


class TestRejects(unittest.TestCase):
    def _assert_blocked(self, sql: str):
        with self.assertRaises(UnsafeSQLError, msg=sql):
            validate(sql, MAX)

    def test_writes(self):
        for sql in (
            "DELETE FROM customers",
            "UPDATE customers SET email = 'x'",
            "INSERT INTO customers (id) VALUES (1)",
            "DROP TABLE customers",
            "ALTER TABLE customers ADD COLUMN x int",
            "TRUNCATE customers",
            "GRANT ALL ON customers TO public",
        ):
            self._assert_blocked(sql)

    def test_stacked_statement(self):
        self._assert_blocked("SELECT 1; DROP TABLE customers")

    def test_stacked_statement_hidden_by_comment(self):
        self._assert_blocked("SELECT 1 -- ok\n; DELETE FROM orders")

    def test_write_inside_cte(self):
        self._assert_blocked(
            "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x"
        )

    def test_schema_introspection(self):
        self._assert_blocked("SELECT table_name FROM information_schema.tables")
        self._assert_blocked("SELECT * FROM pg_catalog.pg_tables")
        self._assert_blocked("SELECT tablename FROM pg_tables")

    def test_select_into(self):
        self._assert_blocked("SELECT * INTO backup_customers")

    def test_sleep_and_settings(self):
        self._assert_blocked("SELECT pg_sleep(30)")
        self._assert_blocked("SELECT current_setting('is_superuser')")

    def test_set_and_explain(self):
        self._assert_blocked("SET default_transaction_read_only = off")
        self._assert_blocked("EXPLAIN SELECT * FROM orders")

    def test_copy_exfiltration(self):
        self._assert_blocked("COPY customers TO '/tmp/out.csv'")

    def test_write_hidden_in_block_comment_trick(self):
        self._assert_blocked("SELECT 1 /* x */; /* y */ DROP TABLE orders")

    def test_quoted_identifier_cannot_smuggle_catalog(self):
        self._assert_blocked('SELECT * FROM "pg_tables"')

    def test_escape_string_backslash_quote(self):
        self._assert_blocked(r"SELECT e'\'' ; DELETE FROM orders")

    def test_empty_and_sentinel(self):
        self._assert_blocked("")
        self._assert_blocked(sql_guard.NO_DATA_SENTINEL)

    def test_non_select_start(self):
        self._assert_blocked("VACUUM FULL")


class TestIdentifierStripping(unittest.TestCase):
    def test_drops_id_columns(self):
        from agents.responder import strip_identifiers  # noqa: PLC0415

        rows = [{"id": 7, "customer_id": 3, "full_name": "Ann", "total": 12}]
        self.assertEqual(strip_identifiers(rows), [{"full_name": "Ann", "total": 12}])

    def test_drops_rows_that_were_only_ids(self):
        from agents.responder import strip_identifiers  # noqa: PLC0415

        self.assertEqual(strip_identifiers([{"id": 1}]), [])


if __name__ == "__main__":
    unittest.main()
