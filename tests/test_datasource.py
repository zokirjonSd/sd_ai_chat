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
