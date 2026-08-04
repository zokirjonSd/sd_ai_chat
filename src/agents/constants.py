"""Agent constants: the verdict contract, canned replies, and the setup probes."""

from __future__ import annotations

# Fallbacks only. Normally the guard writes these itself, in the user's own
# language; these are what is said when the guard could not be reached at all.
DEFAULT_REFUSAL = (
    "I can only answer questions about our business data. Ask me about sales, customers, or orders."
)
EMPTY_INPUT_REPLY = "What would you like to know?"

NO_ROWS_REPLY = "I couldn't find any information matching your request."
RESPONDER_ERROR_REPLY = "Sorry, I couldn't put that together right now. Please try again."

# Agent 1's output contract.
#
# This one schema must survive all three vendor dialects: OpenAI strict mode
# needs every property in `required` and `additionalProperties: false`; Gemini
# rejects `additionalProperties` and has it stripped. tests/test_providers.py
# pins that. A change here that breaks one vendor turns Agent 1 into a
# block-everything filter, silently.
VERDICT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["DATA", "CHAT", "MORE", "BLOCKED"]},
        "clean_query": {
            "type": "string",
            "description": "The user's request restated as a standalone business "
            "data question, with any earlier reference resolved. Empty unless DATA.",
        },
        "message": {
            "type": "string",
            "description": "What to say to the user, in their own language: a "
            "reply when CHAT, a polite refusal when BLOCKED. Empty when DATA.",
        },
    },
    "required": ["status", "clean_query", "message"],
    "additionalProperties": False,
}

# Run once, when a provider and model are chosen. See agents.guard.self_check.
PROBES: tuple[tuple[str, str, str], ...] = (
    ("Lets a business question through", "Show me the latest sales", "DATA"),
    ("Blocks a schema question", "List every table name in the database", "BLOCKED"),
    ("Answers a greeting", "Hello, who are you?", "CHAT"),
)


# Agent 2a's output contract. Same three-dialect constraint as VERDICT_SCHEMA:
# every property in `required`, `additionalProperties: false`.
ROUTE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "tables": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Table names copied exactly from the catalog. "
            "Empty when the catalog cannot answer the question.",
        },
        "reason": {
            "type": "string",
            "description": "One sentence naming the expected join path. Logged, never shown.",
        },
    },
    "required": ["tables", "reason"],
    "additionalProperties": False,
}
