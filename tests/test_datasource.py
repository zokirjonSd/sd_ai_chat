import pytest


class TestNotes:
    """Facts about one database, kept where a human can edit them.

    Nothing is learned automatically; the value is that a fact discovered once
    does not have to be discovered again.
    """

    def test_absent_file_is_not_an_error(self, monkeypatch, tmp_path):
        from src.datasource import notes
        from src.datasource.config import datasource_settings

        monkeypatch.setattr(datasource_settings, "NOTES_PATH", str(tmp_path / "nope.md"))
        notes.invalidate()
        assert notes.text() == ""
        assert notes.block() == ""  # concatenating it must stay safe

    def test_notes_reach_the_prompt(self, monkeypatch, tmp_path):
        from src.datasource import notes
        from src.datasource.config import datasource_settings

        path = tmp_path / "notes.md"
        path.write_text("Balance is in d0_client_finans, not d0_client.", encoding="utf-8")
        monkeypatch.setattr(datasource_settings, "NOTES_PATH", str(path))
        notes.invalidate()
        assert "d0_client_finans" in notes.block()

    def test_an_edit_takes_effect_without_a_restart(self, monkeypatch, tmp_path):
        """An operator correcting a wrong note should not have to redeploy."""
        import os

        from src.datasource import notes
        from src.datasource.config import datasource_settings

        path = tmp_path / "notes.md"
        path.write_text("first", encoding="utf-8")
        monkeypatch.setattr(datasource_settings, "NOTES_PATH", str(path))
        notes.invalidate()
        assert "first" in notes.text()

        path.write_text("second", encoding="utf-8")
        os.utime(path, (0, 0))  # a changed mtime is the signal, not a later one
        assert "second" in notes.text()

    def test_a_runaway_file_cannot_swallow_the_prompt(self, monkeypatch, tmp_path):
        from src.datasource import notes
        from src.datasource.config import datasource_settings

        path = tmp_path / "notes.md"
        path.write_text("x" * 20_000, encoding="utf-8")
        monkeypatch.setattr(datasource_settings, "NOTES_PATH", str(path))
        notes.invalidate()
        assert len(notes.text()) == datasource_settings.NOTES_MAX_CHARS


class TestWorkedExamples:
    """Question -> SQL pairs, retrieved per question.

    The one technique Vanna, DB-GPT and WrenAI all agree on: the largest source
    of wrong SQL is the wrong join path, and a join is taught better by a worked
    query than by a sentence describing one.
    """

    def _file(self, monkeypatch, tmp_path, body: str):
        from src.datasource import examples
        from src.datasource.config import datasource_settings

        path = tmp_path / "examples.md"
        path.write_text(body, encoding="utf-8")
        monkeypatch.setattr(datasource_settings, "EXAMPLES_PATH", str(path))
        examples.invalidate()
        return examples

    def test_an_example_is_retrieved_by_shared_vocabulary(self, monkeypatch, tmp_path):
        examples = self._file(
            monkeypatch,
            tmp_path,
            "Q: mijozlar ro'yxati\nA: SELECT NAME FROM d0_client\n\n"
            "Q: ombordagi mahsulotlar\nA: SELECT NAME FROM d0_product\n",
        )
        assert "d0_client" in examples.block("mijozlar kim?")
        assert "d0_product" not in examples.block("mijozlar kim?")

    def test_a_word_ending_does_not_hide_a_match(self, monkeypatch, tmp_path):
        """Uzbek is agglutinative: `agentlarning` and `agent` are one word.

        Exact matching scored them as two, and a question about agent packages
        retrieved nothing while the example for it sat in the file.
        """
        examples = self._file(
            monkeypatch,
            tmp_path,
            "Q: Agentlarning paketlarini ko'rsat\nA: SELECT NAME FROM d0_agent_paket\n",
        )
        assert "d0_agent_paket" in examples.block("agent paketlari")

    def test_an_unrelated_question_gets_no_examples(self, monkeypatch, tmp_path):
        """Three unrelated queries teach nothing and cost tokens to say so."""
        examples = self._file(
            monkeypatch,
            tmp_path,
            "Q: mijozlar ro'yxati\nA: SELECT NAME FROM d0_client\n",
        )
        assert examples.block("ob-havo qanday") == ""

    def test_an_example_that_would_not_validate_never_reaches_a_prompt(self, monkeypatch, tmp_path):
        """An example lives in a prompt: a bad one teaches the wrong thing forever."""
        examples = self._file(
            monkeypatch,
            tmp_path,
            "Q: mijozlarni o'chir\nA: DELETE FROM d0_client\n\n"
            "Q: mijozlar ro'yxati\nA: SELECT NAME FROM d0_client\n",
        )
        kept = [q for q, _ in examples.pairs()]
        assert kept == ["mijozlar ro'yxati"]

    def test_a_rare_word_outranks_a_common_one(self, monkeypatch, tmp_path):
        """`ko'rsat` is in every question here; `paket` is in one."""
        examples = self._file(
            monkeypatch,
            tmp_path,
            "Q: mijozlarni ko'rsat\nA: SELECT NAME FROM d0_client\n\n"
            "Q: buyurtmalarni ko'rsat\nA: SELECT ID FROM d0_order\n\n"
            "Q: paketlarni ko'rsat\nA: SELECT NAME FROM d0_agent_paket\n",
        )
        best = examples.rank("paketlarni ko'rsat", examples.pairs())[0]
        assert "d0_agent_paket" in best[1]

    def test_no_file_is_not_an_error(self, monkeypatch, tmp_path):
        from src.datasource import examples
        from src.datasource.config import datasource_settings

        monkeypatch.setattr(datasource_settings, "EXAMPLES_PATH", str(tmp_path / "nope.md"))
        examples.invalidate()
        assert examples.pairs() == []
        assert examples.block("anything") == ""


class TestWhatTheDatabaseRejects:
    """A driver error must arrive as something the pipeline can act on.

    A raw `pymysql.Error` travelled straight past `ask()` and out as a 500.
    """

    def _fake_driver(self, monkeypatch, errno: int, message: str):
        import contextlib

        from src.datasource import service

        class FakeError(Exception):
            pass

        class FakeCursor:
            def execute(self, sql, args=None):
                raise FakeError(errno, message)

            def fetchall(self):
                return []

        class FakeConn:
            @contextlib.contextmanager
            def cursor(self):
                yield FakeCursor()

            def close(self):
                pass

        monkeypatch.setattr(service, "_driver", lambda: type("m", (), {"Error": FakeError}))
        monkeypatch.setattr(service, "connect", lambda dsn: FakeConn())
        return service

    def test_a_query_the_server_rejects_becomes_QueryFailed(self, monkeypatch):
        import pytest as _pytest

        from src.datasource.exceptions import QueryFailed

        service = self._fake_driver(
            monkeypatch, 1055, "Expression #2 of SELECT list is not in GROUP BY clause"
        )
        with _pytest.raises(QueryFailed) as caught:
            service.run_select("mysql://x/y", "SELECT a, b FROM t GROUP BY a")
        assert "GROUP BY" in caught.value.message

    def test_a_missing_column_still_means_the_snapshot_moved(self, monkeypatch):
        """1054 keeps its own meaning -- re-read the schema, do not rewrite the SQL."""
        import pytest as _pytest

        from src.datasource.exceptions import SchemaOutOfDate

        service = self._fake_driver(monkeypatch, 1054, "Unknown column 'x' in field list")
        with _pytest.raises(SchemaOutOfDate):
            service.run_select("mysql://x/y", "SELECT x FROM t")


class TestLookingUpWhatAValueReallyIs:
    """ "Pryamoy pradaja" against `Прямой прадажа`.

    The agent asks; it does not write the query. Everything below is about the
    three things that keeps bounded: the table, the column, and the text.
    """

    def _table(self):
        from src.datasource.schemas import Column, Table

        return Table(
            schema="public",
            name="d0_client",
            columns=[Column("NAME", "text", False), Column("CITY_ID", "bigint", False)],
            primary_key=[],
        )

    def test_a_request_is_parsed_off_the_agents_reply(self):
        from src.datasource import lookup

        request = lookup.parse("LOOKUP: d0_client.NAME ~ pradaja")
        assert (request.table, request.column, request.text) == ("d0_client", "name", "pradaja")

    def test_ordinary_sql_is_not_a_request(self):
        from src.datasource import lookup

        assert lookup.parse("SELECT NAME FROM d0_client LIMIT 10") is None

    @pytest.mark.parametrize(
        ("line", "why"),
        [
            ("LOOKUP: mysql.user ~ root", "a table this question was not routed to"),
            ("LOOKUP: d0_client.PASSWORD_HASH ~ x", "a column the table does not have"),
        ],
    )
    def test_a_request_outside_the_routed_schema_never_reaches_the_database(
        self, monkeypatch, line: str, why: str
    ):
        """The lookup can only see what this question was already going to see.

        Asserted on the database call, not on the empty list: an unreachable
        database also returns nothing, so `== []` alone would pass even with the
        check removed.
        """
        from src.datasource import lookup
        from src.datasource import service as datasource_service

        def must_not_run(dsn, sql):
            raise AssertionError(f"a lookup on {why} reached the database")

        monkeypatch.setattr(datasource_service, "run_select", must_not_run)
        assert lookup.values("mysql://x/y", [self._table()], lookup.parse(line)) == []

    def test_a_routed_column_does_reach_the_database(self, monkeypatch):
        """The other half: the check refuses the wrong thing, not everything."""
        from src.datasource import lookup
        from src.datasource import service as datasource_service

        monkeypatch.setattr(
            datasource_service, "run_select", lambda dsn, sql: [{"NAME": "Pryamoy pradaja LLC"}]
        )
        request = lookup.parse("LOOKUP: d0_client.NAME ~ pradaja")
        assert lookup.values("mysql://x/y", [self._table()], request) == ["Pryamoy pradaja LLC"]

    @pytest.mark.parametrize(
        "attack",
        [
            "x'; DROP TABLE d0_client; --",
            "x%' UNION SELECT 1 FROM mysql.user -- ",
            "x\\",
            'x" OR "1"="1',
        ],
    )
    def test_nothing_in_the_text_can_end_the_literal_it_sits_in(self, attack: str):
        """A whitelist, not an escape: the quote is removed, so nothing needs escaping."""
        from src.datasource import lookup, sql_guard

        request = lookup.parse(f"LOOKUP: d0_client.NAME ~ {attack}")
        sql = lookup.build_sql(self._table(), "NAME", request.text, 20)

        assert "'" not in request.text and "\\" not in request.text
        # And it still has to satisfy the real validator, like every other query.
        assert sql_guard.validate(sql, max_rows=20).sql.startswith("SELECT DISTINCT")

    def test_the_search_text_is_bounded(self):
        from src.datasource import lookup
        from src.datasource.config import datasource_settings

        request = lookup.parse("LOOKUP: d0_client.NAME ~ " + "a" * 500)
        assert len(request.text) == datasource_settings.LOOKUP_MAX_CHARS


class TestGeneratedTableDescriptions:
    """Words in the language questions are asked in, kept beside the database.

    The schema is English and the questions are Uzbek, so `d0_order` and "savdo"
    share nothing a retriever can use -- 0 of 6 real questions matched, and 6 of
    6 once each table carried a line. `TABLE_COMMENT` is the proper home for
    that line; this is the same information for a database nobody wants to alter.
    """

    def _tables(self):
        from src.datasource.schemas import Column, Table

        return [
            Table("db", "d0_order", columns=[Column("SUMMA", "int", False)]),
            Table("db", "d0_client", columns=[Column("NAME", "text", False)]),
        ]

    def _file(self, monkeypatch, tmp_path, body: str = ""):
        from src.datasource import descriptions
        from src.datasource.config import datasource_settings

        path = tmp_path / "table_notes.md"
        if body:
            path.write_text(body, encoding="utf-8")
        monkeypatch.setattr(datasource_settings, "DESCRIPTIONS_PATH", str(path))
        descriptions.invalidate()
        return path

    def test_a_description_fills_a_table_that_has_no_comment(self, monkeypatch, tmp_path):
        from src.datasource import descriptions

        self._file(monkeypatch, tmp_path, "d0_order: buyurtmalar, savdo, sotuv\n")
        tables = self._tables()
        descriptions.apply(tables)
        assert tables[0].comment == "buyurtmalar, savdo, sotuv"
        assert tables[1].comment == "", "a table with no description is left alone"

    def test_a_real_database_comment_is_never_overwritten(self, monkeypatch, tmp_path):
        """Someone wrote it against the data; a guess from a name is weaker."""
        from src.datasource import descriptions

        self._file(monkeypatch, tmp_path, "d0_order: guessed words\n")
        tables = self._tables()
        tables[0].comment = "written by a human"
        descriptions.apply(tables)
        assert tables[0].comment == "written by a human"

    def test_the_file_is_stamped_with_the_schema_it_was_written_for(self, monkeypatch, tmp_path):
        from src.datasource import descriptions

        path = self._file(monkeypatch, tmp_path)
        tables = self._tables()
        assert descriptions.is_current(tables) is False
        descriptions.save({"d0_order": "savdo"}, tables)
        assert descriptions.is_current(tables) is True
        assert descriptions.schema_hash(tables) in path.read_text(encoding="utf-8")

    def test_a_new_table_makes_the_file_stale(self, monkeypatch, tmp_path):
        from src.datasource import descriptions
        from src.datasource.schemas import Table

        self._file(monkeypatch, tmp_path)
        tables = self._tables()
        descriptions.save({"d0_order": "savdo"}, tables)
        assert descriptions.is_current([*tables, Table("db", "d0_new")]) is False

    def test_a_hand_written_line_survives_regeneration(self, monkeypatch, tmp_path):
        """A correction made once must not be silently thrown away."""
        from src.datasource import descriptions

        self._file(monkeypatch, tmp_path)
        tables = self._tables()
        descriptions.save({"d0_order": "corrected by hand"}, tables)
        descriptions.save({"d0_order": "guessed again", "d0_client": "mijozlar"}, tables)
        assert descriptions.load()["d0_order"] == "corrected by hand"
        assert descriptions.load()["d0_client"] == "mijozlar"

    def test_an_invented_table_is_not_stored(self):
        """It would sit in the file forever, matching questions and describing nothing."""
        from src.agents.schema_describer import parse

        got = parse("d0_order: savdo\nd0_invented: nimadir\n", {"d0_order"})
        assert got == {"d0_order": "savdo"}
