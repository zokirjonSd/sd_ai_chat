"""Provider registry and schema translation. No network, no API keys.

Agent 1 fails closed, so a provider that mangles the verdict schema turns into
an app that blocks every question with no clue why. These tests pin the
translation for each vendor dialect.
"""

from __future__ import annotations

import pytest

from src import providers
from src.agents.constants import VERDICT_SCHEMA
from src.providers.gemini import to_gemini_schema
from src.providers.openai import to_openai_schema


class TestRegistry:
    def test_all_three_are_registered(self):
        assert {p.id for p in providers.available()} == {"anthropic", "openai", "gemini"}

    @pytest.mark.parametrize("provider", providers.available(), ids=lambda p: p.id)
    def test_satisfies_the_protocol(self, provider):
        assert isinstance(provider, providers.Provider)
        assert provider.id and provider.label and provider.key_hint

    def test_unknown_provider_raises(self):
        with pytest.raises(providers.ProviderError):
            providers.get("nope")


class TestOpenAITranslation:
    def test_wraps_in_strict_json_schema(self):
        out = to_openai_schema(VERDICT_SCHEMA)
        assert out["type"] == "json_schema"
        assert out["json_schema"]["strict"] is True
        assert out["json_schema"]["schema"] is VERDICT_SCHEMA

    def test_rejects_schema_strict_mode_would_silently_break_on(self):
        """Strict mode needs every property in `required`; a violation must be loud.

        If this slipped through, OpenAI would refuse the request, the guard would
        read that as a block, and every question would be rejected.
        """
        with pytest.raises(providers.ProviderError):
            to_openai_schema(dict(VERDICT_SCHEMA, required=["status"]))

    def test_rejects_open_schema(self):
        loose = {k: v for k, v in VERDICT_SCHEMA.items() if k != "additionalProperties"}
        with pytest.raises(providers.ProviderError):
            to_openai_schema(loose)


class TestGeminiTranslation:
    def test_strips_additional_properties(self):
        assert "additionalProperties" not in to_gemini_schema(VERDICT_SCHEMA)

    def test_strips_nested_additional_properties(self):
        nested = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "inner": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"a": {"type": "string"}},
                },
                "list": {
                    "type": "array",
                    "items": {"type": "object", "additionalProperties": False},
                },
            },
        }
        out = to_gemini_schema(nested)
        assert "additionalProperties" not in out
        assert "additionalProperties" not in out["properties"]["inner"]
        assert "additionalProperties" not in out["properties"]["list"]["items"]

    def test_keeps_everything_else(self):
        out = to_gemini_schema(VERDICT_SCHEMA)
        assert out["properties"]["status"]["enum"] == ["DATA", "CHAT", "MORE", "BLOCKED"]
        assert set(out["required"]) == set(VERDICT_SCHEMA["required"])

    def test_does_not_mutate_the_input(self):
        before = dict(VERDICT_SCHEMA)
        to_gemini_schema(VERDICT_SCHEMA)
        assert before == VERDICT_SCHEMA
        assert "additionalProperties" in VERDICT_SCHEMA


def test_verdict_schema_survives_every_dialect():
    """The one schema must translate for all three vendors without losing meaning."""
    to_openai_schema(VERDICT_SCHEMA)  # raises if incompatible
    gemini = to_gemini_schema(VERDICT_SCHEMA)
    for field in ("status", "clean_query", "message"):
        assert field in gemini["properties"]
        assert field in VERDICT_SCHEMA["required"]


class TestTheGeminiModelPicker:
    """ListModels returns what Google published; not what this key can call.

    A retired model is still listed, then answers 404 -- or on the free tier a
    429 with `limit: 0`. Offering one means the person picks it, setup fails,
    and they pick again until something works.
    """

    def model(self, name, *, desc="", thinking=None, actions=("generateContent",)):
        class M:
            pass

        m = M()
        m.name = f"models/{name}"
        m.description = desc
        m.thinking = thinking
        m.supported_actions = list(actions)
        m.display_name = None
        return m

    def usable(self, raw):
        from src.providers.gemini import GeminiProvider

        return [m.id for m in GeminiProvider()._usable(raw)]

    def test_a_model_described_as_deprecated_is_not_offered(self):
        raw = [
            self.model("gemini-2.5-flash"),
            self.model("gemini-2.5-pro", desc="Deprecated: use gemini-3 instead."),
        ]
        assert self.usable(raw) == ["gemini-2.5-flash"]

    def test_old_generations_are_dropped_without_naming_them(self):
        """Worked out from the list, so a new generation moves this on its own."""
        raw = [
            self.model("gemini-1.0-pro"),
            self.model("gemini-1.5-flash"),
            self.model("gemini-2.0-flash"),
            self.model("gemini-2.5-flash"),
            self.model("gemini-3-pro"),
        ]
        assert self.usable(raw) == ["gemini-3-pro", "gemini-2.5-flash"]

    def test_a_latest_alias_survives_whatever_is_retired(self):
        """It points at what Google serves today, which is the whole point."""
        raw = [
            self.model("gemini-1.5-pro"),
            self.model("gemini-3-pro"),
            self.model("gemini-flash-latest"),
        ]
        assert "gemini-flash-latest" in self.usable(raw)

    def test_a_model_that_cannot_generate_is_not_offered(self):
        raw = [
            self.model("gemini-2.5-flash"),
            self.model("gemini-embedding-001", actions=("embedContent",)),
        ]
        assert self.usable(raw) == ["gemini-2.5-flash"]

    def test_effort_comes_from_the_api_rather_than_the_name(self):
        from src.providers.gemini import GeminiProvider

        raw = [
            self.model("gemini-9-flash", thinking=True),
            self.model("gemini-9-lite", thinking=False),
        ]
        got = {m.id: m.supports_effort for m in GeminiProvider()._usable(raw)}
        assert got == {"gemini-9-flash": True, "gemini-9-lite": False}

    def test_an_empty_result_is_an_error_rather_than_an_empty_picker(self):
        import pytest as _pytest

        from src.providers.exceptions import ProviderError

        with _pytest.raises(ProviderError):
            self.usable([self.model("gemini-embedding-001", actions=("embedContent",))])
