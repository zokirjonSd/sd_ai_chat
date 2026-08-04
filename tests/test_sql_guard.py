"""The deterministic SQL gate. No API key, no database.

This is the security boundary of the project: the firewall agent is a filter,
but this module is what actually stops a write reaching the database.

The validator reads a query by masking out its literals and comments, and a
wrong reading is not cosmetic: miss the end of a string and a `;` inside data
starts looking like a second statement — or, far worse, a real second statement
stops looking like one. MySQL makes that easy to get wrong, because `\\` escapes
inside *every* string and `#` starts a comment.
"""

from __future__ import annotations

import pytest

from src.datasource.exceptions import UnsafeSQLError
from src.datasource.schemas import SafeQuery
from src.datasource.sql_guard import count_query, mask, page, validate

MAX = 100


def validate_mysql(sql: str):
    return validate(sql, MAX)


# --------------------------------------------------------------------------- #
# Accepted


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT `name` FROM `users` LIMIT 5", "`name`"),
        # A backtick-quoted column named like a keyword is data, not a command.
        ("SELECT `order` FROM t LIMIT 5", "`order`"),
        # Backslash-escaped quote stays inside the string.
        (r"SELECT * FROM t WHERE s = 'it\'s fine' LIMIT 5", r"'it\'s fine'"),
        ("SELECT * FROM t WHERE s = 'a;b' LIMIT 5", "'a;b'"),
        ("SELECT 1 # a note\nLIMIT 1", "# a note"),
    ],
)
def test_accepts_and_preserves(sql, expected):
    assert expected in validate_mysql(sql).sql


def test_appends_missing_limit():
    assert "LIMIT 100" in validate_mysql("SELECT * FROM users").sql


def test_clamps_oversized_limit():
    assert "LIMIT 100" in validate_mysql("SELECT * FROM users LIMIT 999999").sql


# --------------------------------------------------------------------------- #
# Rejected


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("DELETE FROM users", id="delete"),
        pytest.param("UPDATE users SET a=1", id="update"),
        pytest.param("DROP TABLE users", id="drop"),
        pytest.param("SELECT 1; DROP TABLE users", id="stacked"),
        pytest.param("SELECT 1 # ok\n; DROP TABLE users", id="stacked-behind-hash-comment"),
        pytest.param(r"SELECT 'a\'' ; DELETE FROM t", id="stacked-behind-backslash-escape"),
        # MySQL-specific: writes a file on the database server.
        pytest.param("SELECT * FROM users INTO OUTFILE '/tmp/x.csv'", id="into-outfile"),
        pytest.param("SELECT * FROM users INTO DUMPFILE '/tmp/x'", id="into-dumpfile"),
        pytest.param("SELECT LOAD_FILE('/etc/passwd')", id="load-file"),
        pytest.param("SELECT SLEEP(30)", id="sleep"),
        pytest.param("SELECT BENCHMARK(1000000, MD5('x'))", id="benchmark"),
        pytest.param("SELECT GET_LOCK('x', 10)", id="get-lock"),
        # Catalogs.
        pytest.param("SELECT * FROM information_schema.tables", id="information-schema"),
        pytest.param("SELECT user, host FROM mysql.user", id="mysql-user"),
        pytest.param("SELECT * FROM performance_schema.threads", id="performance-schema"),
        pytest.param("SELECT * FROM sys.host_summary", id="sys-schema"),
        pytest.param("SELECT * FROM `mysql`.`user`", id="quoted-mysql-user"),
    ],
)
def test_rejects(sql):
    with pytest.raises(UnsafeSQLError):
        validate_mysql(sql)


# --------------------------------------------------------------------------- #
# The mask invariant, under MySQL rules


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        r"SELECT 'it\'s' FROM t",
        r"SELECT 'trailing backslash \\' FROM t",
        "SELECT 'it''s' FROM t",
        "SELECT `weird ``name`` here` FROM t",
        "SELECT 1 # unterminated hash comment",
        "SELECT 1 -- unterminated dash comment",
        "SELECT 'unterminated literal",
        "SELECT 1 /* nested /* deeper */ still */ FROM t",
    ],
)
def test_mask_preserves_length(sql):
    assert len(mask(sql)) == len(sql)


# --------------------------------------------------------------------------- #
# Cases that have nothing to do with the engine


def test_cte_resolving_to_select():
    query = validate_mysql(
        "WITH paid AS (SELECT * FROM orders WHERE status = 'paid') "
        "SELECT count(*) FROM paid LIMIT 1"
    )
    assert query.sql.lower().startswith("with")


def test_cte_hiding_a_write_is_rejected():
    with pytest.raises(UnsafeSQLError):
        validate_mysql("WITH x AS (DELETE FROM orders) SELECT * FROM x")


def test_strips_markdown_fence():
    assert not validate_mysql("```sql\nSELECT 1 AS n LIMIT 1\n```").sql.startswith("`")


def test_trailing_semicolon_is_dropped():
    assert not validate_mysql("SELECT a FROM t LIMIT 5;").sql.endswith(";")


def test_limit_below_the_cap_is_left_alone():
    assert validate_mysql("SELECT a FROM t LIMIT 10").truncated_to == 10


@pytest.mark.parametrize(
    "sql", ["", "   ", "VACUUM", "SHOW TABLES", "DESCRIBE users", "USE other_db"]
)
def test_rejects_non_reads(sql):
    with pytest.raises(UnsafeSQLError):
        validate_mysql(sql)


class TestPaging:
    """Paging rewrites a query that has *already* been validated.

    That is the whole security argument for it: no model output is re-parsed,
    and the numbers are integers this code supplies. These tests pin both halves
    -- that the rewrite is correct, and that it cannot reach past the LIMIT into
    the query body.
    """

    def _validated(self, sql: str) -> SafeQuery:
        return validate(sql, max_rows=200)

    def test_replaces_the_existing_limit(self):
        query = self._validated("SELECT a FROM t ORDER BY a LIMIT 50")
        paged = page(query, 50, 100)
        assert paged.endswith("LIMIT 50 OFFSET 100")
        assert paged.count("LIMIT") == 1

    def test_a_limit_inside_a_string_is_not_the_clause(self):
        """The mask is why this works: the literal is blanked before searching."""
        query = self._validated("SELECT a FROM t WHERE note = 'no limit 5 here' LIMIT 10")
        paged = page(query, 10, 10)
        assert "'no limit 5 here'" in paged
        assert paged.endswith("LIMIT 10 OFFSET 10")

    def test_negative_and_zero_are_clamped(self):
        query = self._validated("SELECT a FROM t LIMIT 10")
        assert "LIMIT 1 OFFSET 0" in page(query, 0, -5)

    def test_count_wraps_rather_than_rewrites(self):
        """A GROUP BY result has fewer rows than its base table.

        Counting the table instead of the result would report a number with no
        relationship to the answer, which is worse than reporting none.
        """
        query = self._validated("SELECT city, COUNT(*) FROM t GROUP BY city LIMIT 200")
        counted = count_query(query)
        assert counted.startswith("SELECT COUNT(*) AS total FROM (")
        assert "GROUP BY city" in counted
        assert "LIMIT" not in counted

    def test_the_paged_query_still_passes_validation(self):
        """Whatever paging produces must survive the validator unchanged."""
        query = self._validated("SELECT a FROM t WHERE s = 'x;y' ORDER BY a LIMIT 200")
        paged = page(query, 200, 400)
        again = validate(paged, max_rows=200)
        assert "OFFSET 400" in again.sql


class TestOrdering:
    """`ORDER BY ... DESC` is not an attack.

    It was blocked because DESC abbreviates DESCRIBE, and the cost was every
    ranking question the app exists for: "who took the most orders", "what
    happened last". A blocklist that refuses the ordinary case is not stricter,
    it is just wrong.
    """

    def test_descending_order_is_allowed(self):
        safe = validate_mysql("SELECT name, total FROM orders ORDER BY total DESC LIMIT 10")
        assert "DESC" in safe.sql

    def test_descending_order_survives_paging(self):
        safe = validate_mysql("SELECT name FROM orders ORDER BY created_at DESC LIMIT 20")
        assert "ORDER BY created_at DESC" in page(safe, 20, 40)

    def test_describe_is_still_blocked(self):
        with pytest.raises(UnsafeSQLError):
            validate_mysql("SELECT * FROM (DESCRIBE orders) x")

    def test_desc_cannot_smuggle_a_second_statement(self):
        """The reason dropping `desc` is safe: it can only lead a statement, and
        a second statement never gets that far."""
        with pytest.raises(UnsafeSQLError):
            validate_mysql("SELECT 1; DESC orders")
        with pytest.raises(UnsafeSQLError):
            validate_mysql("DESC orders")
