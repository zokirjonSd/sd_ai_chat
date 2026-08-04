"""CLI entrypoint for the three-agent SQL chat.

    python main.py                       # interactive
    python main.py "show me latest sales"
    python main.py --debug "..."         # also print the verdict and the SQL
"""

from __future__ import annotations

import argparse
import logging
import sys

import db
import pipeline


def _print(result: pipeline.Result, debug: bool) -> None:
    if debug:
        if result.verdict is not None:
            print(f"[guard]  {result.verdict.render()}", file=sys.stderr)
        if result.sql:
            print(f"[sql]    {result.sql}", file=sys.stderr)
            print(f"[rows]   {result.row_count}", file=sys.stderr)
    print(result.answer)


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask questions about your business data.")
    parser.add_argument("question", nargs="*", help="Question to ask. Omit for a REPL.")
    parser.add_argument("--debug", action="store_true", help="Show the guard verdict and SQL.")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    if args.question:
        try:
            _print(pipeline.ask(" ".join(args.question)), args.debug)
        except db.DatabaseUnavailable as exc:
            print(f"Database not reachable: {exc}", file=sys.stderr)
            return 1
        return 0

    print("Ask about your business data. Ctrl-D or 'exit' to quit.\n")
    while True:
        try:
            question = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if question.lower() in {"exit", "quit"}:
            return 0
        if not question:
            continue
        try:
            _print(pipeline.ask(question), args.debug)
        except db.DatabaseUnavailable as exc:
            print(f"Database not reachable: {exc}", file=sys.stderr)
            return 1
        print()


if __name__ == "__main__":
    raise SystemExit(main())
