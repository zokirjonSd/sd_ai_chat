"""One JSON line per answered question.

`docs/optimization.md` ranks this first, above every prompt and model change,
for one reason: without it each change is a guess and the ones that make things
worse are invisible. Every failure this project has fixed so far -- `DESC`
blocked, empty tables, split routing, IDs stripping rows away -- was found by a
person noticing a bad answer. A file like this finds them the same day.

What it is *for*, in the order the value arrives:

1. **Did a change help?** Per-stage milliseconds and token-shaped counts, so
   "it feels faster" becomes a number.
2. **A golden question set.** Real questions, phrased the way real people phrase
   them, with the SQL each produced. Imagination does not produce these.
3. **Do questions repeat?** The one measurement that says whether a query
   memory is worth building at all.
4. **What to write down next.** A question that routed nowhere, or produced no
   rows, is a candidate line for `data/notes.md` or `data/examples.md`.

What is deliberately **not** written:

- **The result rows.** They are the business data this app exists to protect,
  and a log is not where they belong. Only counts.
- **The answer's table.** Since the table is now drawn in code it is part of the
  answer text, so the answer is truncated to its opening sentence.
- **The API key, the password, the DSN.** Nothing here reaches the model or the
  database, so nothing here needs them.

Failure is swallowed. A log that can break an answer is worse than no log.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.chat.config import chat_settings

if TYPE_CHECKING:  # pragma: no cover - import cycle at runtime, types only
    from src.chat.schemas import TurnResult
    from src.sessions.models import ChatContext

log = logging.getLogger(__name__)

# Appends are small and line-sized, but two threads writing at once could still
# interleave. FastAPI runs these handlers in a threadpool, so this is not
# hypothetical.
_lock = threading.Lock()


def enabled() -> bool:
    return bool(chat_settings.JOURNAL_PATH)


def begin(ctx: ChatContext, user_input: str, *, kind: str = "ask") -> dict[str, Any]:
    """Open a record for one turn. Cheap enough to do before deciding to log."""
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "kind": kind,
        "conversation": ctx.active_id,
        "provider": ctx.provider_id,
        "model": ctx.model,
        "turn": len(ctx.turns) + 1,
        "question": user_input,
        "ms": {},
    }


@contextmanager
def timed(record: dict[str, Any], stage: str):
    """Record how long one stage took, whether or not it succeeded."""
    start = time.perf_counter()
    try:
        yield
    finally:
        record["ms"][stage] = round((time.perf_counter() - start) * 1000)


def write(record: dict[str, Any], result: TurnResult) -> None:
    """Finish the record with the outcome and append it. Never raises."""
    if not enabled():
        return
    try:
        record["ms"]["total"] = sum(v for k, v in record["ms"].items() if k != "total")
        verdict = result.verdict
        record.update(
            {
                "status": verdict.status if verdict else None,
                "clean_query": verdict.clean_query if verdict else "",
                "stage": str(result.stage),
                "blocked": result.blocked,
                "tables": result.tables,
                "sql": result.sql,
                "rows": result.row_count,
                "total_rows": result.total,
                "answer": _sentence(result.answer),
                "setup_error": result.setup_error,
            }
        )
        _append(record)
    except Exception:  # noqa: BLE001 - a log must never break an answer
        log.exception("could not write the question journal")


def _sentence(answer: str) -> str:
    """The prose an answer opens with, without the table under it.

    `responder.respond` joins the two with a blank line, so the split is exact
    rather than a guess. Truncating alone was not enough: the sentence is short,
    so 200 characters of a 200-row answer is 190 characters of somebody's
    customer list -- the business data this file exists to stay out of.
    """
    return answer.split("\n\n", 1)[0][: chat_settings.JOURNAL_ANSWER_CHARS]


def _append(record: dict[str, Any]) -> None:
    path = Path(chat_settings.JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str)
    with _lock, path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
