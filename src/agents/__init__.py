"""The agents that make up the chat pipeline.

Three run per message -- `guard`, `sql_writer`, `responder` -- orchestrated by
`src/chat/service.py`. `example_writer` runs once at setup and is not in the
request path.

Submodules are imported on demand: importing this package must not require an
API key or a vendor SDK.
"""

__all__ = ["base", "example_writer", "guard", "responder", "sql_writer"]
