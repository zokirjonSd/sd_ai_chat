"""Session store and conversation context. No network, no database."""

from __future__ import annotations

import pytest

from src.agents.config import agents_settings
from src.datasource.service import build_dsn, redact
from src.sessions.models import ChatContext, Turn
from src.sessions.service import SessionStore


class TestSessionStore:
    def test_new_id_per_unknown_cookie(self):
        store = SessionStore()
        first, _ = store.load(None)
        second, _ = store.load(None)
        assert first != second
        assert store.count() == 2

    def test_same_id_returns_same_entry(self):
        store = SessionStore()
        sid, entry = store.load(None)
        entry.ctx.api_key = "secret"
        _, again = store.load(sid)
        assert again is entry

    def test_sessions_are_isolated(self):
        """The whole point of the store: one user's key must not leak to another."""
        store = SessionStore()
        _, a = store.load(None)
        _, b = store.load(None)
        a.ctx.api_key = "key-a"
        a.ctx.model = "model-a"
        assert b.ctx.api_key == ""
        assert b.ctx.model == ""

    def test_unknown_id_does_not_resurrect_a_session(self):
        store = SessionStore()
        sid, entry = store.load(None)
        entry.ctx.api_key = "secret"
        new_id, fresh = store.load("forged-token")
        assert new_id != sid
        assert fresh.ctx.api_key == ""

    def test_drop_removes_it(self):
        store = SessionStore()
        sid, _ = store.load(None)
        store.drop(sid)
        assert store.count() == 0
        again, entry = store.load(sid)
        assert again != sid
        assert entry.ctx.api_key == ""

    def test_expired_session_is_evicted(self):
        store = SessionStore(ttl_s=0)
        sid, entry = store.load(None)
        entry.ctx.api_key = "secret"
        new_id, fresh = store.load(sid)
        assert new_id != sid
        assert fresh.ctx.api_key == ""


class TestChatContext:
    def test_choosing_an_ai_is_all_a_session_has_to_do(self):
        """The database is server configuration, so it is not a session gate."""
        ctx = ChatContext()
        assert not ctx.ai_ready
        ctx.provider_id, ctx.api_key, ctx.model = "anthropic", "k", "m"
        assert ctx.ai_ready
        assert ctx.ready

    def test_a_long_conversation_is_kept_whole(self):
        """The context is the chat, not the last few messages.

        Trimming to a fixed number of turns made the assistant forget what was
        said ten messages ago, which is exactly when a follow-up needs it. The
        limit is a character budget instead, so an ordinary conversation fits
        entirely and only an extreme one is trimmed at all.
        """
        ctx = ChatContext()
        for i in range(100):
            ctx.record(Turn(question=f"q{i}", sql=f"SELECT {i}", row_count=1))
        assert len(ctx.turns) == 100
        assert ctx.recent_questions() == [f"q{i}" for i in range(100)]

    def test_history_stays_inside_its_budget(self):
        ctx = ChatContext()
        long_question = "x" * 500
        for _ in range(agents_settings.HISTORY_CHARS // 100):
            ctx.record(Turn(question=long_question, sql=None, row_count=0))
        kept = ctx.recent_questions()
        assert 0 < len(kept) < len(ctx.turns)
        assert sum(len(q) + 1 for q in kept) <= agents_settings.HISTORY_CHARS + len(long_question)

    def test_turns_have_a_backstop(self):
        """A session nobody ever closes must not grow without end."""
        ctx = ChatContext()
        for i in range(agents_settings.MAX_TURNS + 10):
            ctx.record(Turn(question=f"q{i}", sql=None, row_count=0))
        assert len(ctx.turns) == agents_settings.MAX_TURNS
        assert ctx.turns[-1].question == f"q{agents_settings.MAX_TURNS + 9}"

    def test_recent_pairs_skips_turns_without_sql(self):
        ctx = ChatContext()
        ctx.record(Turn(question="a", sql=None, row_count=0))
        ctx.record(Turn(question="b", sql="SELECT 1", row_count=1))
        assert ctx.recent_questions() == ["a", "b"]
        assert ctx.recent_pairs() == [("b", "SELECT 1")]

    def test_redacted_never_includes_secrets(self):
        ctx = ChatContext(provider_id="anthropic", api_key="sk-ant-secret", model="m")
        assert "sk-ant-secret" not in repr(ctx.redacted())


class TestDsn:
    def test_password_is_masked(self):
        dsn = build_dsn(host="h", port=3306, dbname="d", user="u", password="p@ss w/rd")
        assert "p@ss" not in redact(dsn)
        assert "u:***@" in redact(dsn)

    @pytest.mark.parametrize(
        ("password", "encoded"), [("a@b:c/d", "a%40b%3Ac%2Fd"), ("p w", "p%20w")]
    )
    def test_special_characters_are_encoded(self, password, encoded):
        dsn = build_dsn(host="h", port=3306, dbname="d", user="u", password=password)
        assert encoded in dsn
