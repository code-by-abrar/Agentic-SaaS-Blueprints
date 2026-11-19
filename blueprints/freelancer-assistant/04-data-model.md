# 4. Data Model

> PostgreSQL in production, SQLite in the MVP. The two ideas that shape the schema: an analysis always points to the **exact profile version** it was made with, and the **AI's draft is never overwritten** by the freelancer's edits, because the difference between them is the best eval data you will get.

## Entity relationships

```mermaid
erDiagram
    users ||--o{ workspace_members : "belongs to"
    workspaces ||--o{ workspace_members : has
    users ||--o{ profiles : owns
    profiles ||--o{ profile_versions : "saved as"
    users ||--o{ jobs : "looked at"
    jobs ||--o{ analyses : "analysed by"
    profile_versions ||--o{ analyses : "used by"
    jobs ||--o| proposals : has
    proposals ||--o{ proposal_edits : "edited as"
    jobs ||--o{ follow_ups : "reminded by"
    users ||--o{ usage_events : "spent"

    users {
        uuid id PK
        text email
        text timezone
        text explain_language
        text plan
        timestamptz created_at
    }
    workspaces {
        uuid id PK
        text name
    }
    workspace_members {
        uuid workspace_id FK
        uuid user_id FK
        text role
    }
    profiles {
        uuid id PK
        uuid user_id FK
        uuid current_version_id FK
    }
    profile_versions {
        uuid id PK
        uuid profile_id FK
        jsonb data
        timestamptz created_at
    }
    jobs {
        uuid id PK
        uuid user_id FK
        uuid workspace_id FK
        text source
        text platform
        text url
        text post_text
        text post_hash
        text client_timezone
        text title
        text status
        text stage
        date sent_on
        timestamptz created_at
    }
    analyses {
        uuid id PK
        uuid job_id FK
        uuid profile_version_id FK
        text kind
        text model
        text prompt_version
        jsonb raw_output
        jsonb checked
        int fit_score
        text fit_label
        jsonb usage
        timestamptz created_at
    }
    proposals {
        uuid id PK
        uuid job_id FK
        uuid analysis_id FK
        text ai_text
        text current_text
        jsonb flags
        text sent_text
        timestamptz sent_at
    }
    proposal_edits {
        uuid id PK
        uuid proposal_id FK
        text text
        jsonb flags
        timestamptz created_at
    }
    follow_ups {
        uuid job_id FK
        int number
        date due_on
        text status
        text draft_text
        jsonb draft_flags
        date done_on
        timestamptz notified_at
    }
    usage_events {
        uuid id PK
        uuid user_id FK
        uuid job_id FK
        text kind
        text model
        int input_tokens
        int output_tokens
        int cache_read_tokens
        numeric cost_usd
        timestamptz created_at
    }
```

## Tables

### Users, workspaces and profiles

| Table | Column | Notes |
|---|---|---|
| `users` | `timezone` | IANA name (`Asia/Karachi`). Decides what "today" means for reminders |
| | `explain_language` | `en`, `roman-ur` or `ur`: the language of the fit summary |
| | `plan` | `free`, `pro`, `team`; limits are checked against `usage_events` |
| `workspaces`, `workspace_members` | `role` | `owner` or `member`, for agencies. A solo freelancer has no workspace |
| `profiles` | `current_version_id` | The version new analyses use. One profile per user; an agency member has their own |
| `profile_versions` | `data` | The whole validated profile as JSONB: skills, portfolio, floors, hours, avoid list, links. **Never updated**; saving creates a new row |

Why versions instead of editing in place: the IDs the model cites (`K1`, `P2`, `A1`) are positions in one version of the profile. If the freelancer adds a skill at the top, `K1` means something else. Pointing each analysis at its version keeps old analyses readable. Why JSONB and not one table per skill: the profile is always read and written whole, it is small (a few KB), and its shape is validated by the same Pydantic model in the app.

### Jobs and analyses

| Table | Column | Notes |
|---|---|---|
| `jobs` | `source` | `paste`, `extension`, `email` |
| | `post_text` | The post as the user gave it. Deleted by the retention job for old skipped and lost jobs |
| | `post_hash` | SHA-256 of the normalized post. Pasting the same post twice opens the existing job instead of paying for a second analysis |
| | `status` | `queued`, `analyzing`, `ready`, `failed`: the AI's progress |
| | `stage` | `new`, `sent`, `replied`, `won`, `lost`, `skipped`: the freelancer's pipeline |
| | `sent_on` | The date the freelancer says they applied, in their time zone |
| `analyses` | `kind` | `triage` (cheap, score only) or `full` (with proposal). See [07-cost.md](07-cost.md#how-to-bring-cost-down) |
| | `raw_output` | The model's JSON exactly as returned. Needed to debug a check and to build evals |
| | `checked` | The checked analysis the UI shows: every claim marked verified or not, the score breakdown |
| | `prompt_version` | A short hash of the prompt and schema, so eval results can be compared across prompt changes |
| | `usage` | Tokens and estimated cost of this call |

### Proposals and follow-ups

| Table | Column | Notes |
|---|---|---|
| `proposals` | `ai_text` | The AI's draft. **Never changed** |
| | `current_text`, `flags` | The freelancer's version and the result of `check_proposal()` on it |
| | `sent_text`, `sent_at` | Frozen copy of what was marked sent |
| `proposal_edits` | | One row per save. Shows how drafts are changed before sending; the most useful eval signal |
| `follow_ups` | `number`, `due_on` | 1 to 3, dates from the scheduling rules ([02-architecture.md](02-architecture.md#reminders)) |
| | `status` | `pending`, `done`, `skipped`, `cancelled` |
| | `notified_at` | Set by the scheduler in the same transaction that sends the notification, so a second run doesn't notify twice |
| `usage_events` | | One row per Claude call: plan limits, billing checks and cost dashboards |

## Indexes

| Index | Serves |
|---|---|
| `jobs (user_id, created_at DESC)` | The job list |
| `jobs (user_id, stage)` | Pipeline counts and filters |
| `UNIQUE jobs (user_id, post_hash)` | Duplicate post detection |
| `follow_ups (due_on) WHERE status = 'pending'` | The scheduler's due query; stays small because finished reminders drop out |
| `analyses (job_id, created_at DESC)` | The latest analysis of a job |
| `usage_events (user_id, created_at)` | "How many full analyses this month?" |

## Key queries

Reminders due today **in each user's own time zone**:

```sql
SELECT f.job_id, f.number, f.due_on, j.title, u.id AS user_id
FROM follow_ups f
JOIN jobs j  ON j.id = f.job_id
JOIN users u ON u.id = j.user_id
WHERE f.status = 'pending'
  AND f.notified_at IS NULL
  AND j.stage = 'sent'
  AND f.due_on <= (now() AT TIME ZONE u.timezone)::date
ORDER BY u.id, f.due_on;
```

Plan limit before a full analysis:

```sql
SELECT count(*) FROM usage_events
WHERE user_id = $1 AND kind = 'full'
  AND created_at >= date_trunc('month', now() AT TIME ZONE $2) AT TIME ZONE $2;
```

Reply rate by fit label, the number that shows whether the score is useful:

```sql
SELECT a.fit_label,
       count(*) FILTER (WHERE j.stage IN ('sent', 'replied', 'won', 'lost')) AS sent,
       count(*) FILTER (WHERE j.stage IN ('replied', 'won'))               AS replied
FROM jobs j
JOIN LATERAL (SELECT fit_label FROM analyses WHERE job_id = j.id ORDER BY created_at DESC LIMIT 1) a ON true
WHERE j.user_id = $1
GROUP BY a.fit_label;
```

(A job that was lost may or may not have had a reply; track `replied_at` separately if you need exact reply rates.)

## Multi-tenant isolation

| Rule | How |
|---|---|
| Every row belongs to a user | `user_id` on `jobs`, `profiles`, `usage_events`; child tables reach it through `job_id` |
| Agencies see members' jobs only through the workspace | `workspace_id` on `jobs`, and membership checked in the service layer |
| Defence in depth | PostgreSQL row-level security on `jobs` and `profiles` with `current_setting('app.user_id')`, set per request |
| No cross-user caching | The cached prompt prefix contains one user's profile and is only reused for that user's requests |

## Retention and deletion

Job posts often contain other people's details: a client's name, company, sometimes a phone number. Keep them only as long as they are useful.

| Data | Kept | Why |
|---|---|---|
| Post text and raw model output, skipped or lost jobs | 90 days, then deleted (title, score and stage stay for stats) | Not useful after the job is closed |
| Post text and proposals, won jobs | Until the user deletes them | The user may need what they promised |
| Profile versions | The current one and those still used by a job | Old versions with no jobs are removed |
| Usage events | 13 months | Billing questions and yearly comparisons |
| Everything for a deleted account | Removed within 30 days, including backups on their normal rotation | User expectation and data protection law |

"Delete job" removes the post, the analyses, the proposal, its edits and the reminders at once (`ON DELETE CASCADE`). The MVP does the same.

## MVP vs production

| Area | MVP (`mvp/app/db.py`) | Production |
|---|---|---|
| Database | SQLite, one file, standard library only | PostgreSQL |
| Users | One profile row (`id = 1`) | Users, workspaces, row-level security |
| Profile history | The profile JSON copied into each job (`profile_json`) | `profile_versions` referenced by `analyses` |
| Analyses | One per job (`analysis_json`), replaced on retry | One row per attempt, with `raw_output` and `prompt_version` |
| Proposal | `proposal_ai`, `proposal_text`, `proposal_edited` on the job | `proposals` + `proposal_edits` |
| Usage | `usage_json` summed per job | `usage_events`, one per call |
| Reminders | `follow_ups` table, due list computed on page load | Same table plus `notified_at` and a scheduler |
| Retention | Manual delete | Scheduled clean-up job |
