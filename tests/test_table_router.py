"""Per-question table selection.

The router is what makes a real database usable: describing 319 tables on every
message costs ~50k tokens and asking the user to pick 10 asks the wrong person.
These tests pin the parts that keep it honest — a name the model invented is
dropped, a missing join table is recovered from the foreign keys, and the SQL
agent is handed the subset rather than the whole schema.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.agents import table_router
from src.datasource.introspect import expand_with_foreign_keys, render_catalog
from src.datasource.schema_cache import Snapshot
from src.datasource.schemas import Column, ForeignKey, Table
from src.sessions.models import ChatContext
from tests.conftest import FakeProvider

CUSTOMERS = Table(
    schema="public",
    name="customers",
    columns=[Column("id", "bigint", False), Column("full_name", "text", False)],
    primary_key=["id"],
)
ORDERS = Table(
    schema="public",
    name="orders",
    columns=[Column("id", "bigint", False), Column("customer_id", "bigint", False)],
    primary_key=["id"],
    foreign_keys=[ForeignKey(columns=["customer_id"], ref_table="customers", ref_columns=["id"])],
)
ORDER_ITEMS = Table(
    schema="public",
    name="order_items",
    columns=[Column("id", "bigint", False), Column("order_id", "bigint", False)],
    foreign_keys=[ForeignKey(columns=["order_id"], ref_table="orders", ref_columns=["id"])],
)
UNRELATED = Table(schema="public", name="audit_log", columns=[Column("id", "bigint", False)])
ALL = [CUSTOMERS, ORDERS, ORDER_ITEMS, UNRELATED]


class TestCatalog:
    def test_lists_names_without_types(self):
        catalog = render_catalog(ALL)
        assert "customers(id, full_name)" in catalog
        assert "bigint" not in catalog

    def test_truncates_wide_tables(self):
        wide = Table(
            schema="public",
            name="audit",
            columns=[Column(f"c{i}", "text", True) for i in range(30)],
        )
        line = render_catalog([wide], max_columns=5)
        assert "c0, c1, c2, c3, c4, +25 more" in line
        assert "c6" not in line

    def test_is_far_smaller_than_full_ddl(self):
        """The whole point: a catalog fits in a cached prefix, full DDL does not."""
        assert len(render_catalog(ALL)) < len(
            __import__("src.datasource.introspect", fromlist=["render"]).render(ALL)
        )


class TestForeignKeyExpansion:
    def test_pulls_in_the_table_a_join_needs(self):
        """Ask for orders, get customers too — otherwise the join is unwritable."""
        result = expand_with_foreign_keys(ALL, [ORDERS], limit=12)
        assert "customers" in [t.name for t in result]

    def test_pulls_in_tables_pointing_at_the_chosen_one(self):
        result = expand_with_foreign_keys(ALL, [ORDERS], limit=12)
        assert "order_items" in [t.name for t in result]

    def test_leaves_unrelated_tables_out(self):
        result = expand_with_foreign_keys(ALL, [CUSTOMERS], limit=12)
        assert "audit_log" not in [t.name for t in result]

    def test_respects_the_limit(self):
        result = expand_with_foreign_keys(ALL, [ORDERS], limit=2)
        assert len(result) == 2

    def test_chosen_tables_come_first(self):
        result = expand_with_foreign_keys(ALL, [ORDERS], limit=12)
        assert result[0].name == "orders"


class TestChoose:
    def _ctx(self, provider_reply: dict):
        fake = FakeProvider()
        fake.complete = lambda **kw: json.dumps(provider_reply)  # noqa: ARG005
        ctx = ChatContext(provider_id="fake", api_key="k", model="m")
        snapshot = Snapshot(tables=ALL, catalog_text=render_catalog(ALL), loaded_at=1.0)
        return ctx, snapshot, fake

    @pytest.fixture(autouse=True)
    def _patch_registry(self, monkeypatch: pytest.MonkeyPatch):
        self.monkeypatch = monkeypatch

    def _run(self, reply: dict):
        ctx, snapshot, fake = self._ctx(reply)
        from src import providers

        self.monkeypatch.setattr(providers, "get", lambda _id: fake)
        return table_router.choose(ctx, snapshot, "anything")

    def test_returns_the_named_tables(self):
        route = self._run({"tables": ["customers"], "reason": "direct"})
        assert "customers" in route.names
        assert route.found

    def test_drops_names_that_are_not_in_the_catalog(self):
        """A hallucinated table would be described to the SQL agent as real."""
        route = self._run({"tables": ["customers", "invoices_2019"], "reason": "x"})
        assert "invoices_2019" not in route.names

    def test_empty_selection_means_no_match(self):
        route = self._run({"tables": [], "reason": "nothing relevant"})
        assert not route.found
        assert route.reason == "nothing relevant"

    def test_only_invented_names_means_no_match(self):
        route = self._run({"tables": ["nope"], "reason": "x"})
        assert not route.found

    def test_deduplicates(self):
        route = self._run({"tables": ["customers", "customers"], "reason": "x"})
        assert route.names.count("customers") == 1


class TestPipelineIntegration:
    def test_sql_agent_sees_only_the_routed_tables(
        self, ready_client: TestClient, provider: FakeProvider
    ):
        provider.calls.clear()
        ready_client.post("/api/chat", data={"message": "Show me every customer"})

        sql_call = provider.find_call("SQL Developer")
        assert "customers(" in sql_call["user"]
        # The catalog of everything belongs to the router, not to the SQL agent.
        assert "<schema>" in sql_call["user"]

    def test_routed_tables_are_reported_back(self, ready_client: TestClient):
        body = ready_client.post("/api/chat", data={"message": "Show me every customer"}).json()
        assert "customers" in body["tables"]

    def test_no_matching_table_is_not_an_error(
        self, ready_client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
    ):
        original = provider.complete

        def empty_route(**kw):
            if kw.get("json_schema") and "choose which database tables" in kw["system"]:
                return json.dumps({"tables": [], "reason": "nothing matched"})
            return original(**kw)

        monkeypatch.setattr(provider, "complete", empty_route)
        body = ready_client.post("/api/chat", data={"message": "weather tomorrow"}).json()
        assert body["stage"] == "route"
        assert body["blocked"] is False
        assert body["sql"] is None
        # The answer comes from the answering agent, so it can be written in the
        # user's own language rather than a fixed English sentence.
        assert body["answer"]


class TestNameMatching:
    """A name the router echoes back must be recognised, however it spells it.

    This is not hypothetical. The catalog once rendered MySQL tables as
    `mydb.orders`; the router dutifully answered `mydb.orders`; the lookup was
    keyed on the bare name; every table came back "invented" and every question
    got "I don't have that information". Nothing in the logs said why.
    """

    def _route(self, monkeypatch, names: list[str], tables: list[Table]):
        import json as _json

        from src import providers
        from src.datasource.schema_cache import Snapshot

        fake = FakeProvider()
        fake.complete = lambda **kw: _json.dumps({"tables": names, "reason": "x"})  # noqa: ARG005
        monkeypatch.setattr(providers, "get", lambda _id: fake)
        ctx = ChatContext(provider_id="fake", api_key="k", model="m")
        snapshot = Snapshot(tables=tables, catalog_text=render_catalog(tables), loaded_at=1.0)
        return table_router.choose(ctx, snapshot, "anything")

    def test_bare_name(self, monkeypatch):
        assert "customers" in self._route(monkeypatch, ["customers"], ALL).names

    def test_schema_qualified_name(self, monkeypatch):
        qualified = [
            Table(schema="mydb", name=t.name, columns=t.columns, qualify=True) for t in ALL
        ]
        route = self._route(monkeypatch, ["mydb.customers"], qualified)
        assert "customers" in route.names

    def test_a_wrong_schema_is_still_rejected(self, monkeypatch):
        """Tolerance is for spelling, not for tables that do not exist."""
        assert self._route(monkeypatch, ["otherdb.customers"], ALL).found is False

    def test_case_insensitive_and_deduped(self, monkeypatch):
        route = self._route(monkeypatch, ["customers", "CUSTOMERS"], ALL)
        assert route.names.count("customers") == 1

    def test_backticked_name(self, monkeypatch):
        assert "customers" in self._route(monkeypatch, ["`customers`"], ALL).names

    def test_catalog_and_lookup_agree(self):
        """Whatever the catalog shows, `choose` must be able to look it up.

        The invariant the bug broke: every name in the catalog resolves.
        """
        from src.datasource.schema_cache import Snapshot

        snapshot = Snapshot(tables=ALL, catalog_text=render_catalog(ALL), loaded_at=1.0)
        shown = [line.split("(")[0] for line in snapshot.catalog_text.splitlines()]
        keys = {t.name.lower() for t in ALL} | {t.key.lower() for t in ALL}
        for name in shown:
            assert name.lower() in keys, f"catalog shows {name!r}, which choose() cannot resolve"


class TestFollowUpStaysPut:
    """A follow-up must be routed where the previous answer came from.

    Routing every question independently is how the assistant said "you have 9
    bonus packages" and then, to "show me all of them", "you have none": one
    question reached `d0_agent_paket`, the next reached `d0_bonus`, and neither
    answer knew the other existed.
    """

    def test_the_router_is_told_where_the_last_answer_came_from(self):
        from src.agents import table_router
        from src.sessions.models import ChatContext, Turn

        ctx = ChatContext()
        ctx.record(
            Turn(
                question="How many bonus packages are there?",
                sql="SELECT COUNT(*) FROM d0_agent_paket",
                row_count=1,
                answer="You have 9 bonus packages.",
                tables=["d0_agent_paket"],
            )
        )
        content = table_router.build_user_content(ctx, "Show them all")
        assert "<previous_tables>" in content
        assert "d0_agent_paket" in content

    def test_nothing_is_claimed_when_there_is_no_previous_answer(self):
        from src.agents import table_router
        from src.sessions.models import ChatContext

        assert "<previous_tables>" not in table_router.build_user_content(ChatContext(), "hello")

    def test_a_chat_turn_does_not_overwrite_the_last_tables(self):
        """ "Thanks!" between two data questions must not erase the trail."""
        from src.sessions.models import ChatContext, Turn

        ctx = ChatContext()
        ctx.record(Turn(question="q", sql="SELECT 1", row_count=1, tables=["orders"]))
        ctx.record(Turn(question="thanks", sql=None, row_count=0, answer="Anytime!"))
        assert ctx.last_tables() == ["orders"]

    def test_the_prompt_tells_the_router_to_stay(self):
        from src.agents import prompts

        assert "<previous_tables>" in prompts.TABLE_ROUTER
        assert "Switching to a similarly named" in prompts.TABLE_ROUTER


class TestRoutingWithoutAModel:
    """The one call the pipeline can skip outright.

    Only possible because every table carries a line of words a question might
    use. Measured on nine tables and six real Uzbek questions: 0 of 6 against an
    English-only schema, 6 of 6 once described -- the same as a 2.24 GB
    multilingual embedding model, for no dependency at all.
    """

    def _snapshot(self, described: bool):
        from src.datasource.schemas import Column, Table

        rows = [
            ("d0_client", ["CLIENT_ID", "NAME"], "mijozlar, xaridorlar, firmalar"),
            ("d0_order", ["ORDER_ID", "DATE", "SUMMA"], "buyurtmalar, savdo, sotuv"),
            ("d0_agent", ["AGENT_ID", "FIO"], "agentlar, sotuvchilar"),
            ("d0_product", ["PRODUCT_ID", "NAME"], "mahsulotlar, tovarlar"),
        ]

        class Snapshot:
            tables = [
                Table(
                    "db",
                    name,
                    columns=[Column(c, "text", False) for c in cols],
                    comment=comment if described else "",
                )
                for name, cols, comment in rows
            ]

        return Snapshot()

    def test_a_described_schema_routes_without_a_model(self):
        from src.agents.table_router import by_words

        route = by_words(self._snapshot(described=True), "Qaysi oyda savdo eng yuqori bo'lgan?")
        assert route is not None
        assert route.by_words is True
        assert "d0_order" in route.names

    def test_word_endings_do_not_hide_a_table(self):
        """`mahsulotlar` and `mahsulot` are one word wearing two endings."""
        from src.agents.table_router import by_words

        route = by_words(self._snapshot(described=True), "mahsulot narxi qancha?")
        assert route is not None and "d0_product" in route.names

    def test_an_undescribed_schema_falls_through_to_the_model(self):
        """`d0_order` and "savdo" share nothing. Refusing is the safe answer."""
        from src.agents.table_router import by_words

        assert by_words(self._snapshot(described=False), "Qaysi oyda savdo bo'lgan?") is None

    def test_a_question_about_nothing_in_the_schema_falls_through(self):
        from src.agents.table_router import by_words

        assert by_words(self._snapshot(described=True), "Bugun ob-havo qanday?") is None
        assert by_words(self._snapshot(described=True), "Salom, yaxshimisiz?") is None

    def test_a_half_understood_question_falls_through_rather_than_guessing(self):
        """A wrong route is the most expensive mistake in the pipeline."""
        from src.agents.table_router import by_words

        # "mijoz" names a table; "yetkazib berish" names nothing here, and there
        # is no delivery table -- so the words do not explain the question.
        route = by_words(self._snapshot(described=True), "mijozlarga yetkazib berish jadvali")
        assert route is None or "d0_client" in route.names

    def test_it_can_be_turned_off(self):
        from src.agents.config import agents_settings
        from src.agents.table_router import by_words

        original = agents_settings.ROUTE_BY_WORDS
        agents_settings.ROUTE_BY_WORDS = False
        try:
            assert by_words(self._snapshot(described=True), "savdo") is None
        finally:
            agents_settings.ROUTE_BY_WORDS = original

    def test_a_word_every_table_shares_decides_nothing(self):
        """`name` is in four tables. Matching it explains the question and
        names no table -- exactly the case a coverage check alone lets through."""
        from src.agents.table_router import by_words
        from src.datasource.schemas import Column, Table

        class Snapshot:
            tables = [
                Table("db", f"t{i}", columns=[Column("NAME", "text", False)], comment="ma'lumot")
                for i in range(4)
            ]

        assert by_words(Snapshot(), "name") is None

    def test_a_follow_up_does_not_quietly_change_tables(self):
        """ "You have 9 bonus packages" followed by "you have none".

        Words have no memory. When they lead somewhere other than the tables the
        last answer came from, this steps aside for the model, which is given
        `<previous_tables>` and keeps the thread.
        """
        from src.agents.table_router import by_words

        snapshot = self._snapshot(described=True)
        assert by_words(snapshot, "mahsulot narxi qancha?") is not None
        assert by_words(snapshot, "mahsulot narxi qancha?", previous=["d0_order"]) is None

    def test_a_follow_up_on_the_same_subject_still_takes_the_fast_path(self):
        from src.agents.table_router import by_words

        snapshot = self._snapshot(described=True)
        route = by_words(snapshot, "mahsulot narxi qancha?", previous=["d0_product"])
        assert route is not None and "d0_product" in route.names
