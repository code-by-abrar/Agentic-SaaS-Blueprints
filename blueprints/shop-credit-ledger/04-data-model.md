# 4. Data Model

## Entity relationships

```mermaid
erDiagram
    SHOP ||--o{ SHOP_USER : has
    SHOP ||--o{ CUSTOMER : has
    CUSTOMER ||--o{ ENTRY : "has ledger of"
    ENTRY |o--o| ENTRY : "reversed by"
    CUSTOMER ||--o{ REMINDER : receives
    SHOP ||--o{ CONVERSATION : has
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION ||--o{ ENTRY : "created"
    SHOP_USER ||--o{ ENTRY : "recorded / confirmed"

    SHOP {
        uuid id PK
        text name
        text phone
        int confirm_above
        text timezone
    }
    CUSTOMER {
        uuid id PK
        uuid shop_id FK
        text name
        text label
        text phone
        bool reminders_opt_in
    }
    ENTRY {
        uuid id PK
        uuid shop_id FK
        uuid customer_id FK
        text kind
        bigint amount
        bigint delta
        text status
        uuid reverses_entry_id FK
        text source_text
    }
    REMINDER {
        uuid id PK
        uuid customer_id FK
        bigint balance
        text status
    }
```

## Tables

### `entries` (the ledger)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | |
| `shop_id` | uuid | For row-level security; also on every other table |
| `customer_id` | uuid | |
| `kind` | text | `credit` (goods or cash given on credit), `payment` (money received), `reversal` (correction) |
| `amount` | bigint | Whole rupees, always positive. **Never a float** |
| `delta` | bigint | Effect on the balance: `+amount`, `-amount`, or minus the reversed entry's delta |
| `status` | text | `confirmed`, `pending`, `rejected`. The only column that ever changes, and only from `pending` |
| `reverses_entry_id` | uuid null | For corrections |
| `note` | text | "flour 10 kg" |
| `source_text` | text | The shopkeeper's message or voice transcript, for audit |
| `source_message_id` | text | WhatsApp message ID; makes webhook retries idempotent |
| `recorded_by` / `decided_by` | uuid | Which shop user wrote / confirmed it |
| `created_at` / `decided_at` | timestamptz | Stored in UTC, shown in the shop's time zone |

Why a separate `delta` column? It makes every balance a single `SUM(delta)`, keeps reversal maths in one place (when the row is written), and makes the sign explicit instead of derived from `kind` in every query.

### `customers`

| Column | Type | Notes |
|---|---|---|
| `id`, `shop_id` | uuid | |
| `name` | text | As the shopkeeper says it |
| `label` | text | "milkman", "street 3": what the shop actually uses to tell people apart |
| `name_normalized` | text | Lowercase ASCII for matching; plus a trigram index |
| `phone` | text | E.164 (`+92…`). Optional |
| `reminders_opt_in` | bool | Required before any automatic reminder |
| `credit_limit` | bigint null | Optional per-customer limit (full product) |

### Other tables

- `reminders`: customer, balance at the time, text, `draft` / `sent` / `failed`, who approved it.
- `conversations`, `messages`: the agent's history in Messages API format, append-only, as in the MVP.
- `shops`, `shop_users`: phone-number login, role (`owner`, `staff`).
- `processed_webhooks`: WhatsApp message IDs already handled.

## Indexes

```sql
CREATE INDEX entries_customer_time ON entries (shop_id, customer_id, created_at DESC);
CREATE INDEX entries_pending       ON entries (shop_id) WHERE status = 'pending';
CREATE UNIQUE INDEX entries_one_active_reversal
    ON entries (reverses_entry_id) WHERE reverses_entry_id IS NOT NULL AND status <> 'rejected';
CREATE UNIQUE INDEX entries_source_message
    ON entries (shop_id, source_message_id) WHERE source_message_id IS NOT NULL;
CREATE INDEX customers_name_trgm   ON customers USING gin (name_normalized gin_trgm_ops);
```

The partial unique index on `reverses_entry_id` makes "never reverse twice" a database guarantee, not only an application check.

## Key queries

```sql
-- Balance of one customer
SELECT COALESCE(SUM(delta), 0) FROM entries
WHERE shop_id = $1 AND customer_id = $2 AND status = 'confirmed';

-- Who owes, oldest unpaid first (aging)
SELECT c.id, c.name, c.label,
       SUM(e.delta) AS balance,
       MAX(e.created_at) FILTER (WHERE e.kind = 'payment') AS last_payment_at
FROM customers c JOIN entries e ON e.customer_id = c.id AND e.status = 'confirmed'
WHERE c.shop_id = $1
GROUP BY c.id
HAVING SUM(e.delta) > 0
ORDER BY last_payment_at NULLS FIRST;
```

At a few thousand entries per customer, computing balances on the fly is fast. If it ever isn't, add a `customer_balances` table updated in the **same transaction** as each entry, and a nightly job that checks it against `SUM(delta)`.

## Concurrency

Two messages for the same customer can arrive at once (owner and helper on different phones). The payment rule reads the balance and then writes, so run each `record_entry` in a transaction that locks the customer row first:

```sql
SELECT id FROM customers WHERE id = $1 FOR UPDATE;
-- read balance, check rules, INSERT entry, COMMIT
```

The MVP is single-process SQLite, where writes are already serialized.

## Multi-tenant isolation

Every table has `shop_id`. Enable PostgreSQL row-level security and set the shop for each request:

```sql
ALTER TABLE entries ENABLE ROW LEVEL SECURITY;
CREATE POLICY shop_isolation ON entries
    USING (shop_id = current_setting('app.shop_id')::uuid);
```

The application sets `app.shop_id` from the authenticated shop at the start of each transaction. A bug in a query then returns nothing instead of another shop's customers. Write a test that proves it.

## Retention and deletion

- A shop's ledger is its own business record: keep it while the shop is active, and let the owner export it any time.
- Customers' names and phone numbers are personal data. When a customer asks to be removed, replace name and phone with a placeholder and keep the amounts, if the shop still needs the totals.
- Voice notes: delete the audio after a short period (for example 30 days) and keep the transcript.
- When a shop closes its account, export and then delete everything after a notice period. Check the data protection law that applies to you.

## MVP vs production

| | MVP | Production |
|---|---|---|
| Database | SQLite, one shop | PostgreSQL, many shops, RLS |
| Amounts | INTEGER rupees | BIGINT rupees (or paisa if you need fractions) |
| Reversal-once rule | Application check | Partial unique index |
| Concurrency | Single process | Row lock per customer |
| Webhook idempotency | Not needed | `source_message_id` unique index |
