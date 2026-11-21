# 4. Data Model

The full product uses PostgreSQL. The MVP uses the same shape in SQLite ([`mvp/app/db.py`](mvp/app/db.py)), without the business and staff tables.

## Entity relationships

```mermaid
erDiagram
    BUSINESS ||--o{ SERVICE : offers
    BUSINESS ||--o{ OPENING_HOURS : has
    BUSINESS ||--o{ CLOSED_DATE : has
    BUSINESS ||--o{ CALL : receives
    BUSINESS ||--o{ BOOKING : holds
    CALL ||--o{ TURN : contains
    CALL ||--o{ HOLD : makes
    CALL ||--o{ CALLBACK : creates
    HOLD |o--o| BOOKING : "becomes"
    SERVICE ||--o{ BOOKING : "is booked as"
    CUSTOMER ||--o{ BOOKING : has

    BUSINESS {
        uuid id
        string name
        string timezone
        int bays
        int slot_step_minutes
        int min_notice_minutes
        int booking_window_days
    }
    SERVICE {
        uuid id
        string code
        string name
        int minutes
        int price
        string price_note
    }
    CALL {
        uuid id
        string channel
        string status
        string end_reason
        int turns
        jsonb history
        jsonb usage
        timestamptz started_at
    }
    TURN {
        bigint id
        int turn_no
        string caller_text
        string reply_text
        int stt_ms
        int llm_ms
        jsonb tools
        jsonb flags
    }
    HOLD {
        string id
        timestamptz start_at
        timestamptz end_at
        int turn_no
        timestamptz expires_at
        string status
    }
    BOOKING {
        string code
        timestamptz start_at
        timestamptz end_at
        string status
        int price
    }
    CUSTOMER {
        uuid id
        string phone
        string name
        string car
    }
    CALLBACK {
        bigint id
        string phone
        string reason
        string status
    }
```

## Tables

### Business setup

| Table | Key columns | Notes |
|---|---|---|
| `businesses` | `id`, `name`, `timezone`, `bays`, `slot_step_minutes`, `min_notice_minutes`, `booking_window_days`, `phone_country_code` | One row per location. The MVP reads the same fields from a JSON file |
| `services` | `business_id`, `code` (e.g. `oil_change`), `name`, `minutes`, `price`, `price_note`, `active` | `code` is what the tool schema's `enum` uses. Deactivate, don't delete: old bookings point at it |
| `opening_hours` | `business_id`, `weekday`, `opens`, `closes` | Several rows per day for breaks (Friday 09:00–12:30 and 14:30–19:00) |
| `closed_dates` | `business_id`, `date`, `reason` | Public holidays, Eid, maintenance days |
| `policies` | `business_id`, `position`, `text` | Short facts the receptionist may repeat |
| `business_versions` | `business_id`, `version`, `snapshot jsonb`, `created_at` | Each change to services, hours or policies makes a new version. Calls store the version they used, so a transcript can be explained later |

### Calls

| Table | Key columns | Notes |
|---|---|---|
| `calls` | `id`, `business_id`, `channel` (`web`, `phone`), `caller_number` (phone only), `language`, `status`, `end_reason`, `turns`, `history jsonb`, `usage jsonb`, `pending_note`, `business_version`, `started_at`, `ended_at` | `history` is the exact Messages API history, thinking blocks included, needed to continue the call. It is deleted with the call |
| `turns` | `call_id`, `turn_no`, `caller_text`, `source` (`greeting`, `voice`, `text`), `reply_text`, `reply_lang`, `stt_ms`, `llm_ms`, `tools jsonb`, `flags jsonb`, `usage jsonb` | The readable transcript and the per-turn timings and cost. `tools` lists each tool call with `ok` and the error code; `flags` lists reply-check results (`unknown_price`, `too_long`, `refused`, `api_error`) |

### Bookings

| Table | Key columns | Notes |
|---|---|---|
| `holds` | `id`, `call_id`, `service_id`, `start_at`, `end_at`, customer fields, `turn_no`, `expires_at`, `status` (`active`, `confirmed`, `released`) | A slot reserved while it is read back. Counts against capacity while `active` and not expired |
| `bookings` | `code`, `business_id`, `call_id`, `service_id`, `customer_id`, `start_at`, `end_at`, `price`, `status` (`booked`, `cancelled`), `cancelled_at`, `cancel_call_id`, `source` (`ai`, `staff`) | `price` is the list price at booking time. Staff can book from the front desk too (`source = staff`) |
| `lookups` | `call_id`, `code`, `turn_no` | `find_booking` was called for this code in this turn; `cancel_booking` needs a later turn |
| `customers` | `id`, `business_id`, `phone` (E.164), `name`, `car` | Full product: recognise returning callers by number (with consent). The MVP stores customer fields on each booking |
| `callbacks` | `id`, `call_id`, `name`, `phone`, `reason`, `status` (`open`, `done`), `done_by`, `done_at` | The front desk's to-do list |

## Indexes

| Index | For |
|---|---|
| `bookings (business_id, status, start_at)` | Capacity checks and the day sheet |
| `holds (business_id, status, start_at)` | Capacity checks (active holds) |
| `bookings (business_id, code)` unique | Look-up by code |
| `calls (business_id, started_at desc)` | The call log |
| `callbacks (business_id, status, created_at)` | Open callbacks first |
| `turns (call_id, turn_no)` unique | Transcript order; also stops two turns with the same number |

## Key queries

**Busy intervals overlapping a requested slot** (bookings plus live holds). Two intervals overlap when each starts before the other ends:

```sql
SELECT start_at, end_at FROM bookings
WHERE business_id = $1 AND status = 'booked' AND start_at < $3 AND end_at > $2
UNION ALL
SELECT start_at, end_at FROM holds
WHERE business_id = $1 AND status = 'active' AND expires_at > now()
  AND start_at < $3 AND end_at > $2;
```

The code then counts the busiest moment inside the slot (`max_overlap`) and compares it with the number of bays.

**Hold a slot without double-booking** (PostgreSQL):

```sql
BEGIN;
-- One lock per business and day: concurrent holds for the same day wait their turn.
SELECT pg_advisory_xact_lock(hashtext($business_id || ':' || $day));
-- read busy intervals (not counting this call's own hold) and check capacity in code;
-- only if the slot is free:
UPDATE holds SET status = 'released' WHERE call_id = $call_id AND status = 'active';
INSERT INTO holds (...) VALUES (...);
COMMIT;
```

**Day sheet:**

```sql
SELECT b.code, b.start_at, b.end_at, s.name, b.status, c.name, c.car, c.phone
FROM bookings b JOIN services s ON s.id = b.service_id JOIN customers c ON c.id = b.customer_id
WHERE b.business_id = $1 AND b.start_at >= $2 AND b.start_at < $3
ORDER BY b.start_at;
```

## Times and time zones

- Store every timestamp in UTC (`timestamptz`). The MVP stores UTC ISO strings, which sort correctly as text.
- Opening hours are local clock times in the business's time zone (`Asia/Karachi`). Convert with the IANA time zone database, never a fixed offset, so the same code works for a business in a country with daylight saving time.
- Weekday names are computed from the date in code and returned by the tools. The model never works out a weekday on its own.

## Multi-tenant isolation

Every table carries `business_id`, and every query filters by it. With PostgreSQL row-level security, set `app.business_id` per request and add a policy on each table, so a missing `WHERE` can't leak another business's bookings. The tool layer receives the business from the call record, never from the model.

## Retention and deletion

| Data | Default | Why |
|---|---|---|
| Voice clips (MVP) | Deleted right after speech-to-text (`RECEPTION_KEEP_AUDIO=false`) | Voices are personal data; the text is enough to run the call |
| Phone call recordings (full product) | Off by default; opt-in per business, with a spoken notice | Recording laws differ by country |
| Call history (`history`, thinking blocks) | Delete after the call ends plus a short review window (e.g. 7 days) | Needed only to continue the call and to debug |
| Transcripts (`turns`) | 90 days, configurable | Quality review and evals |
| Bookings | As long as the business needs them for its records | They are business records |
| Callbacks | 90 days after done | |
| Phone numbers | With the booking or callback they belong to | Delete on request (a customer can ask the business to delete their data) |

A customer's delete request removes their bookings' personal fields (name, phone, car), their callbacks, and transcripts that contain their number.

## MVP vs production

| | MVP | Production |
|---|---|---|
| Database | SQLite file, WAL mode, a new connection per operation | PostgreSQL with a connection pool |
| Locking | `BEGIN IMMEDIATE` (locks the whole database for writes, briefly) | Advisory lock per business and day |
| Business setup | JSON file | Tables with versions, edited in an admin app |
| Customers | Fields on each booking | `customers` table, recognised by phone number |
| Tenancy | One business | `business_id` everywhere, row-level security |
