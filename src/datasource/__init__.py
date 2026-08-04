"""The user's MySQL/MariaDB database: connection, introspection, and the SQL gate.

`sql_guard` is the security boundary of this project. `service` opens read-only
connections. `introspect` reads the schema so Agent 2 knows what exists.
"""
