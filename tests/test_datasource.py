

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
