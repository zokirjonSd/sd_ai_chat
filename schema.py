"""The schema + few-shot block injected into the SQL agent's system prompt.

Replace this with your real schema. Keep it stable between requests: it sits in
the cached prefix, so any byte change re-bills the whole prompt.

`load_schema()` reads SCHEMA_FILE (a .sql or .md dump) when that env var is set,
otherwise it falls back to the demo schema below.
"""

from __future__ import annotations

import os
from pathlib import Path

DEMO_SCHEMA_AND_EXAMPLES = """\
### Tables

customers(
  id            bigint primary key,
  full_name     text not null,
  email         text not null,
  city          text,
  created_at    timestamptz not null
)

products(
  id            bigint primary key,
  name          text not null,
  category      text not null,
  price         numeric(12,2) not null,
  is_active     boolean not null default true
)

orders(
  id            bigint primary key,
  customer_id   bigint not null references customers(id),
  status        text not null,          -- 'pending' | 'paid' | 'shipped' | 'cancelled'
  total_amount  numeric(12,2) not null,
  created_at    timestamptz not null
)

order_items(
  id            bigint primary key,
  order_id      bigint not null references orders(id),
  product_id    bigint not null references products(id),
  quantity      integer not null,
  unit_price    numeric(12,2) not null
)

### Examples

Q: Show me the latest sales.
A: SELECT o.id, c.full_name, o.total_amount, o.created_at
   FROM orders o
   JOIN customers c ON c.id = o.customer_id
   WHERE o.status <> 'cancelled'
   ORDER BY o.created_at DESC
   LIMIT 20;

Q: Who bought the "Espresso Machine"?
A: SELECT DISTINCT c.full_name, c.email, o.created_at
   FROM order_items oi
   JOIN orders o ON o.id = oi.order_id
   JOIN customers c ON c.id = o.customer_id
   JOIN products p ON p.id = oi.product_id
   WHERE p.name = 'Espresso Machine' AND o.status <> 'cancelled'
   ORDER BY o.created_at DESC
   LIMIT 50;

Q: What is our total revenue per category this month?
A: SELECT p.category, SUM(oi.quantity * oi.unit_price) AS revenue
   FROM order_items oi
   JOIN orders o ON o.id = oi.order_id
   JOIN products p ON p.id = oi.product_id
   WHERE o.status = 'paid'
     AND o.created_at >= date_trunc('month', now())
   GROUP BY p.category
   ORDER BY revenue DESC
   LIMIT 50;

Q: Which customers spent the most last year?
A: SELECT c.full_name, SUM(o.total_amount) AS lifetime_value
   FROM orders o
   JOIN customers c ON c.id = o.customer_id
   WHERE o.status = 'paid'
     AND o.created_at >= date_trunc('year', now()) - interval '1 year'
     AND o.created_at <  date_trunc('year', now())
   GROUP BY c.full_name
   ORDER BY lifetime_value DESC
   LIMIT 10;
"""


def load_schema() -> str:
    path = os.environ.get("SCHEMA_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8")
    return DEMO_SCHEMA_AND_EXAMPLES
