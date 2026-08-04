"""Replies the chat sends without asking a model."""

from __future__ import annotations

from enum import StrEnum

NEXT_PAGE_LABEL = "Ko'proq"

NOTHING_TO_CONTINUE = "There is nothing to continue — ask a question first."

NO_SCHEMA_MATCH = (
    "I don't have that information available. Could you rephrase, or ask about something else?"
)
GENERIC_ERROR = "Sorry, something went wrong on our side. Please try again."
NO_DATABASE = (
    "I can't reach the data right now. This is a server-side problem, not "
    "something you did — please tell whoever runs this."
)
SCHEMA_CHANGED = (
    "The data I have access to just changed. I've picked up the update — please ask that again."
)


class Stage(StrEnum):
    """Where a turn got to. Mirrored by the progress strip in static/chat.js."""

    GUARD = "guard"
    ROUTE = "route"
    SQL = "sql"
    EXECUTE = "execute"
    RESPOND = "respond"
    DONE = "done"
