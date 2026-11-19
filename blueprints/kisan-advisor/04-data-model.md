# 4. Data Model

## Entity relationships

```mermaid
erDiagram
    ORGANISATION ||--o{ FARMER : serves
    ORGANISATION ||--o{ EXPERT : employs
    FARMER ||--o{ CONVERSATION : has
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION ||--o{ PHOTO : contains
    CONVERSATION ||--o{ CASE : produces
    CASE ||--o{ CASE_REVIEW : "reviewed in"
    EXPERT ||--o{ CASE_REVIEW : writes
    GUIDE_VERSION ||--o{ GUIDE_ENTRY : contains
    GUIDE_VERSION ||--o{ CASE : "used by"

    FARMER {
        uuid id PK
        uuid org_id FK
        text phone_hash
        text district
        text language
        timestamptz consented_at
    }
    PHOTO {
        uuid id PK
        uuid conversation_id FK
        text sha256
        text storage_key
        int width
        int height
        timestamptz delete_after
    }
    CASE {
        uuid id PK
        uuid conversation_id FK
        text kind
        text crop
        text problem_id
        text confidence
        text observed_signs
        text status
        jsonb card
        uuid guide_version_id FK
        text urgency
    }
    CASE_REVIEW {
        uuid id PK
        uuid case_id FK
        uuid expert_id FK
        text note
        text corrected_problem_id
        text verdict
    }
    GUIDE_ENTRY {
        uuid id PK
        uuid guide_version_id FK
        text problem_id
        text crop
        text region
        text season
        jsonb content
        date reviewed_on
        text reviewed_by
    }
```

## Tables

### `cases` (the heart of the system)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | Shown to farmers and experts as a short code (`K-1A2B3C` in the MVP) |
| `org_id` | uuid | Tenant; every query filters on it |
| `conversation_id` | uuid | |
| `kind` | text | `diagnosis` or `expert_request` |
| `crop`, `problem_id` | text | `problem_id` is a guide id, `unknown` or `no-problem-seen` |
| `confidence` | text | `low`, `medium`, `high`, as reported by the model, after the code's caps (no photo → low) |
| `observed_signs` | text | What the model says it saw. Experts use it to check the model's reasoning; evals use it to find "right answer, wrong reason" |
| `status` | text | `advised` → (optionally) `reviewed`; `expert_review` → `reviewed` |
| `card` | jsonb | **Exactly what the farmer was shown**, frozen at the time. If the guide changes later, you can still answer "what did we tell them?" |
| `guide_version_id` | uuid | Which guide produced the card |
| `urgency` | text | From the guide entry; orders the expert queue |
| `model`, `effort`, `usage` | text / jsonb | For cost tracking and for comparing models in evals |
| `created_at`, `reviewed_at` | timestamptz | Response-time metrics |

### `case_reviews`

One row per expert action. A case can be reviewed more than once (a second opinion, or a correction after the farmer sends more photos).

| Column | Notes |
|---|---|
| `verdict` | `agree`, `corrected`, `cannot_tell`. This is your ground truth for evals and for model calibration |
| `corrected_problem_id` | When the expert disagrees |
| `note` | The answer the farmer sees |

### `photos`

| Column | Notes |
|---|---|
| `storage_key` | Object storage path, e.g. `org/<org_id>/photos/<uuid>.jpg`. The MVP keeps bytes in SQLite |
| `sha256` | Unique per conversation: the same photo is stored and billed once |
| `width`, `height` | After resizing; useful for cost estimates |
| `delete_after` | Retention (below) |

**Never stored:** EXIF, GPS, device model, original file name. The media worker removes them before the first write.

### `messages`

Messages API format, append-only, with photo references instead of image bytes (`{"type": "image", "photo_id": ...}`). Expert answers are `system` rows written by the server. The agent rebuilds the exact same image blocks from storage on every call, which keeps the prompt cache and the stored thinking blocks valid.

### `guide_versions` and `guide_entries`

The guide is data, edited by experts, never hard-coded:

- A **version** is published as a whole after review. Cases point at the version they used.
- An **entry** has the problem's content (signs, look-alikes, steps, treatment, flags) plus `region`, `season`, `reviewed_on`, `reviewed_by`.
- An entry past its review date shows a warning to editors; a version with banned or restricted products fails a publish check.

### Other tables

| Table | Purpose |
|---|---|
| `organisations` | Tenants (an extension department, a cooperative…) |
| `farmers` | `phone_hash` (for lookup), the phone number itself encrypted, district, preferred language, consent time |
| `experts` | Staff accounts, roles (`expert`, `senior_expert`, `guide_editor`), crops and districts they cover |
| `conversations` | One per problem thread; a new one after inactivity |
| `audit_log` | Who viewed which photos and cases, who changed the guide |

## Indexes

```sql
-- the expert queue: most urgent, then oldest
CREATE INDEX cases_queue ON cases (org_id, status, urgency DESC, created_at)
  WHERE status = 'expert_review';

-- one farmer's history
CREATE INDEX cases_conversation ON cases (conversation_id, created_at);

-- outbreak view: confirmed problems by district and week
CREATE INDEX cases_outbreak ON cases (org_id, problem_id, created_at);

-- same photo once per conversation
CREATE UNIQUE INDEX photos_once ON photos (conversation_id, sha256);
```

## Key queries

```sql
-- expert queue
SELECT c.*, f.district FROM cases c
JOIN conversations v ON v.id = c.conversation_id
JOIN farmers f ON f.id = v.farmer_id
WHERE c.org_id = $1 AND c.status = 'expert_review'
ORDER BY c.urgency DESC, c.created_at
LIMIT 50;

-- outbreak view: expert-confirmed cases per district per week, small counts hidden
SELECT f.district, c.problem_id, date_trunc('week', c.created_at) AS week, count(*) AS cases
FROM cases c
JOIN case_reviews r ON r.case_id = c.id AND r.verdict = 'agree'
JOIN conversations v ON v.id = c.conversation_id
JOIN farmers f ON f.id = v.farmer_id
WHERE c.org_id = $1
GROUP BY 1, 2, 3
HAVING count(*) >= 5;
```

## Multi-tenant isolation

- Every table has `org_id`, and PostgreSQL row-level security enforces it, not only application code.
- Photos live under an organisation prefix in object storage, and the expert console only gets short-lived signed URLs.
- Experts see only their organisation's cases, and optionally only their crops or districts.

## Privacy, retention and deletion

Farm photos look harmless but aren't: they can show faces, houses, children, vehicles and the exact field, and a phone number links them to a person.

| Data | Keep for | Why |
|---|---|---|
| Photos | e.g. 90 days, then delete, unless the farmer agreed to their use for improving the service | Needed for review and follow-ups; long-term use needs consent |
| Labelled eval photos | Until consent is withdrawn | Only with explicit consent; faces blurred or cropped out |
| Cases and cards | Longer (e.g. 2 years) | "What did we advise?" questions, quality reviews |
| Messages | e.g. 1 year | Context for follow-ups |
| Phone numbers | While the farmer uses the service | Encrypted; hashed for lookup |

Deletion on request removes photos, messages and phone number; cases are kept only in anonymised form (no conversation link). Partners get **aggregates only**, with small counts hidden.

## MVP vs production

| | MVP (`mvp/app/db.py`) | Production |
|---|---|---|
| Database | SQLite, one file | PostgreSQL with RLS |
| Photos | BLOBs in SQLite | Private object storage + signed URLs |
| Tenants | None | `org_id` everywhere |
| Guide | One JSON file | Versioned tables with review dates |
| Reviews | One note on the case | `case_reviews` with verdicts and corrections |
| Retention | None | Lifecycle rules + deletion jobs |
| Audit | None | Every view of a photo or case is logged |
