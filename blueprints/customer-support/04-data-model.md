# 4. Data Model

PostgreSQL with the `pgvector` extension. Every table that holds tenant data has a `tenant_id` column, and row-level security makes sure one tenant can never read another's rows.

## Entity relationships

```mermaid
erDiagram
    TENANTS ||--o{ USERS : "has staff"
    TENANTS ||--o{ CUSTOMERS : "has"
    TENANTS ||--o{ POLICIES : "configures"
    TENANTS ||--o{ INTEGRATIONS : "connects"
    TENANTS ||--o{ KB_SOURCES : "adds"
    KB_SOURCES ||--o{ KB_DOCUMENTS : "produces"
    KB_DOCUMENTS ||--o{ KB_CHUNKS : "split into"
    CUSTOMERS ||--o{ CONVERSATIONS : "starts"
    CONVERSATIONS ||--o{ MESSAGES : "contains"
    MESSAGES ||--o{ TOOL_CALLS : "triggers"
    CONVERSATIONS ||--o{ TICKETS : "handed off as"
    TICKETS ||--o| REFUND_REQUESTS : "may hold"
    USERS ||--o{ TICKETS : "assigned to"
    CONVERSATIONS ||--o{ UNANSWERED_QUESTIONS : "logs"
```

## Tables

### Tenants and people

**`tenants`**: one row per business using the product.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `name` | text | |
| `slug` | text unique | Used in widget URLs |
| `plan` | text | `free`, `starter`, `growth` |
| `widget_public_key` | text unique | Identifies the tenant from the widget; not a secret |
| `created_at` | timestamptz | |

**`users`**: staff of a tenant (human agents, managers, admins).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id` | uuid FK | |
| `email` | citext | Unique per tenant |
| `name` | text | |
| `role` | text | `owner`, `admin`, `manager`, `agent` |
| `created_at` | timestamptz | |

**`customers`**: the tenant's end customers.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id` | uuid FK | |
| `external_id` | text null | Customer ID in the store, when signed in |
| `email` | citext null | |
| `phone` | text null | WhatsApp number (E.164) |
| `name` | text null | |
| `created_at` | timestamptz | |

### Conversations

**`conversations`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id` | uuid FK | |
| `customer_id` | uuid FK null | Null for anonymous web chats |
| `channel` | text | `web`, `email`, `whatsapp` |
| `status` | text | `open`, `handed_off`, `human_active`, `resolved`, `closed` |
| `assigned_user_id` | uuid FK null | Human agent, when one takes over |
| `summary` | text null | AI-written summary, refreshed on handoff and close |
| `csat_score` | smallint null | 1–5, or 1/0 for thumbs |
| `created_at`, `updated_at`, `resolved_at` | timestamptz | |

**`messages`**: stored in Messages API format, **append-only**.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint PK (identity) | Ordering key |
| `tenant_id` | uuid FK | |
| `conversation_id` | uuid FK | |
| `role` | text | `user` or `assistant` (API roles) |
| `author` | text | `customer`, `ai`, `human_agent`, `system` |
| `content` | jsonb | Content blocks exactly as sent/received, including thinking blocks |
| `model` | text null | Model that produced it (assistant rows) |
| `input_tokens`, `output_tokens`, `cache_read_tokens` | int null | For cost tracking |
| `created_at` | timestamptz | |

> **Never `UPDATE` a message row.** Thinking blocks must be sent back exactly as received, and the stored history is also the audit trail. When a human agent takes over, their replies are appended as `assistant` text rows with `author = 'human_agent'`; if the AI later resumes, it sees them as part of the conversation.

**`tool_calls`**: audit log of every tool execution.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint PK | |
| `tenant_id`, `conversation_id`, `message_id` | FK | |
| `tool_name` | text | |
| `input` | jsonb | |
| `output` | jsonb | |
| `is_error` | boolean | |
| `duration_ms` | int | |
| `created_at` | timestamptz | |

### Handoff and actions

**`tickets`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | Show a short code such as `T-4F2A9C` in the UI |
| `tenant_id`, `conversation_id` | FK | |
| `category` | text | `refund`, `damaged_item`, `billing`, `account`, `shipping`, `other` |
| `priority` | text | `low`, `normal`, `high`, `urgent` |
| `status` | text | `open`, `pending`, `resolved` |
| `summary` | text | What the human needs to do |
| `reason` | text | Why it was handed off (`customer_request`, `refund_over_limit`, `refusal`, `max_turns`, …) |
| `customer_email` | citext null | |
| `assigned_user_id` | uuid FK null | |
| `due_at` | timestamptz null | From the tenant's SLA |
| `created_at`, `resolved_at` | timestamptz | |

**`refund_requests`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id` | uuid FK | |
| `order_external_id` | text | Order ID in the store |
| `amount` | numeric(12,2) | Never float for money |
| `currency` | char(3) | |
| `status` | text | `approved`, `pending_review`, `rejected`, `executed`, `failed` |
| `decided_by` | text | `policy` or a user ID |
| `policy_version` | int | Which policy row made the decision |
| `ticket_id` | uuid FK null | |
| `created_at`, `decided_at` | timestamptz | |

A unique index on `(tenant_id, order_external_id)` where `status <> 'rejected'` stops duplicate refunds even if two requests race.

**`policies`**: versioned, so every decision can be traced to the rules in force at the time.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id` | uuid FK | |
| `version` | int | Increases on every change; old rows are kept |
| `refund_auto_approve_limit` | numeric(12,2) | |
| `refund_window_days` | int | |
| `always_human_topics` | text[] | e.g. `{legal, chargeback, safety}` |
| `office_hours` | jsonb | For live handoff messages |
| `created_by`, `created_at` | | |

### Knowledge base

**`kb_sources`**: what the tenant asked us to index.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id` | uuid FK | |
| `type` | text | `url`, `sitemap`, `file`, `markdown` |
| `uri` | text | URL or object-storage key |
| `status` | text | `pending`, `syncing`, `ready`, `error` |
| `last_synced_at` | timestamptz null | |
| `error` | text null | |

**`kb_documents`**: one per page or file.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id`, `source_id` | FK | |
| `title` | text | |
| `url` | text null | Link shown next to citations |
| `content_hash` | text | Skip re-processing when unchanged |
| `updated_at` | timestamptz | |

**`kb_chunks`**: the searchable sections.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `tenant_id`, `document_id` | FK | |
| `heading_path` | text | e.g. `Returns > Return window`; becomes the citation title |
| `paragraphs` | jsonb | Array of strings; each becomes one citable text block |
| `text` | text | Joined paragraphs |
| `tsv` | tsvector | Generated from `heading_path` + `text` |
| `embedding` | vector(N) | N depends on the embedding model |
| `content_hash` | text | Re-embed only when this changes |

**`unanswered_questions`**: feeds the gaps report.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint PK | |
| `tenant_id`, `conversation_id` | FK | |
| `question` | text | |
| `topic` | text null | Filled by a nightly clustering job |
| `created_at` | timestamptz | |

### Integrations and keys

**`integrations`**: `tenant_id`, `type` (`shopify`, `woocommerce`, `rest_api`, `email`, `whatsapp`), `config` (jsonb, **secrets encrypted** with a key from your secrets manager), `status`, `created_at`.

## Indexes

```sql
CREATE INDEX ON messages (conversation_id, id);
CREATE INDEX ON conversations (tenant_id, status, updated_at DESC);
CREATE INDEX ON tickets (tenant_id, status, priority, created_at);
CREATE INDEX ON tool_calls (tenant_id, created_at);
CREATE INDEX ON kb_chunks USING gin (tsv);
CREATE INDEX ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE UNIQUE INDEX one_refund_per_order
    ON refund_requests (tenant_id, order_external_id) WHERE status <> 'rejected';
```

## Hybrid search query

Keyword and vector results merged with reciprocal rank fusion (RRF):

```sql
WITH keyword AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS rank
    FROM kb_chunks, websearch_to_tsquery('english', :query) AS q
    WHERE tenant_id = :tenant_id AND tsv @@ q
    ORDER BY rank
    LIMIT 20
),
semantic AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> :query_embedding) AS rank
    FROM kb_chunks
    WHERE tenant_id = :tenant_id
    ORDER BY embedding <=> :query_embedding
    LIMIT 20
)
SELECT id, SUM(1.0 / (60 + rank)) AS score
FROM (SELECT * FROM keyword UNION ALL SELECT * FROM semantic) AS both_lists
GROUP BY id
ORDER BY score DESC
LIMIT 5;
```

For Urdu or Roman Urdu content, test whether the `english` text-search configuration helps or hurts; the `simple` configuration (no stemming) is often safer for mixed-language text, with vector search covering spelling variation.

## Multi-tenant isolation

Filtering by `tenant_id` in application code is easy to forget in one query. Make the database enforce it:

```sql
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations FORCE ROW LEVEL SECURITY;  -- applies to the table owner too

CREATE POLICY tenant_isolation ON conversations
    USING (tenant_id = current_setting('app.tenant_id')::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid);
```

Repeat for every tenant table. The app sets the tenant at the start of each transaction:

```sql
SET LOCAL app.tenant_id = '6f1c…';
```

- The app connects as a role that is **not** a superuser and does not have `BYPASSRLS`.
- Background jobs set `app.tenant_id` too; a job without it reads nothing.
- Write a test that tries to read tenant B's data with tenant A's setting and expects zero rows.

## Retention and deletion

| Data | Default retention | Notes |
|---|---|---|
| Messages, tool calls | 12 months (tenant setting) | Then delete or anonymise |
| Tickets, refund requests | As long as needed for accounting/disputes | Required for audit |
| Customer records | Until deletion request | A deletion request removes or anonymises the customer and their messages |
| Knowledge base | Until the source is removed | |

## MVP vs production

The MVP ([`mvp/app/db.py`](mvp/app/db.py)) uses SQLite with a subset: `orders` (sample store data, which in production lives in the store), `conversations`, `messages` (append-only), `tickets` and `refunds`. There is no `tenant_id`, no users and no knowledge base tables, since the MVP reads Markdown files from disk.
