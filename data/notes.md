# Notes about this database

Facts the schema cannot state on its own. Every line here was learned by a
question that failed; writing it down is what stops the same question failing
twice. Keep it short — this is pasted into two prompts on every message.

The agents read this file live, so an edit takes effect on the next question.

## Names that look like categories but are not

- **"Pryamoy pradaja" / "Прямой прадажа" is a client name** (`d0_client.NAME`),
  not a sale type. There are two such clients, distinguished by `FIRM_NAME`.
  Filter on `d0_client.NAME`, never on a type or category table.

## Bonus packages

- Agents' bonus packages are `d0_agent_paket` (9 rows). `d0_bonus` is a
  different thing — bonus *rules* — and its `AGENT_ID` matches no agent, so
  joining it to `d0_agent` returns nothing at all. Do not join them.

## Where the readable name lives

Most tables here carry keys, not names. The name almost always comes from the
table the key points at, so a listing needs the join:

- `d0_agent_paket` has **no name column at all** — it is an agent's settings
  package. Identify a row by its agent: `d0_agent_paket.AGENT_ID = d0_agent.AGENT_ID`,
  name `d0_agent.FIO`.
- `PRICE_TYPE` / `VS_PRICE_TYPE` → `d0_price_type.PRICE_TYPE_ID`, name `NAME`.
- `CITY_ID` → `d0_city.CITY_ID`, name `NAME`. `PRODUCT_ID` → `d0_product.PRODUCT_ID`,
  name `NAME`.
- `d0_agent_paket.SETTINGS` is a multi-kilobyte JSON blob. Never select it; it
  fills the entire answer.

## Joins

- Client photos are `d0_client_photo` (`CLIENT_ID`, `URL`). Most clients have
  none, so ask with a LEFT JOIN from `d0_client` -- otherwise "has no photo"
  and "no such client" come back looking identical.

- Orders join clients on `d0_order.CLIENT_ID = d0_client.CLIENT_ID`, and agents
  on `d0_order.AGENT_ID = d0_agent.AGENT_ID`. Do **not** join on `ID` — both
  tables carry an unrelated `ID` column as well.
- An agent's human name is `d0_agent.FIO`. A client's is `d0_client.NAME`.

## Dates and money

- `d0_order.DATE` is when the order was placed; `SUMMA` is its value.
  For "which month", group by `DATE_FORMAT(o.DATE, '%Y-%m')`.
