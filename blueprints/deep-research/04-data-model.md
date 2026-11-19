# 4. Data Model

PostgreSQL in production. The MVP uses SQLite with a smaller version of the same tables ([`mvp/app/db.py`](mvp/app/db.py)).

## Entity relationships

```mermaid
erDiagram
    TEAMS ||--o{ USERS : has
    TEAMS ||--o{ SOURCE_RULES : sets
    TEAMS ||--o{ RESEARCH_JOBS : owns
    USERS ||--o{ RESEARCH_JOBS : asks
    RESEARCH_JOBS ||--|{ RESEARCH_TASKS : "split into"
    RESEARCH_JOBS ||--o{ SOURCES : cites
    RESEARCH_JOBS ||--o{ JOB_EVENTS : logs
    RESEARCH_JOBS ||--o{ MODEL_CALLS : costs
    RESEARCH_JOBS ||--o| REPORTS : produces
    RESEARCH_TASKS ||--o{ FINDINGS : collects
    SOURCES ||--o{ FINDINGS : "quoted in"
    SOURCES ||--o| PAGE_SNAPSHOTS : "text kept in"
    REPORTS ||--o{ REPORT_CITATIONS : contains
    FINDINGS ||--o{ REPORT_CITATIONS : "cited as"

    RESEARCH_JOBS {
        uuid id PK
        uuid team_id FK
        uuid user_id FK
        text question
        text title
        text assumptions
        text status
        numeric budget_usd
        numeric cost_usd
        timestamptz created_at
    }
    RESEARCH_TASKS {
        uuid id PK
        uuid job_id FK
        int position
        text question
        text status
        jsonb stats
        text transcript_key
    }
    SOURCES {
        uuid id PK
        uuid job_id FK
        int number
        text url
        text title
        timestamptz retrieved_at
    }
    FINDINGS {
        uuid id PK
        uuid task_id FK
        uuid source_id FK
        text claim
        text quote
        bool quote_checked
    }
    REPORTS {
        uuid id PK
        uuid job_id FK
        text markdown
        jsonb coverage
        jsonb warnings
    }
```

## Tables

### Teams and people

| Table | Column | Type | Notes |
|---|---|---|---|
| `teams` | `id` | uuid PK | |
| | `name` | text | |
| | `monthly_budget_usd` | numeric(10,2) | Hard cap on research spend per calendar month |
| | `default_job_budget_usd` | numeric(10,2) | Pre-filled budget for new jobs |
| `users` | `id`, `team_id`, `email`, `role` | | Role: `member`, `admin` |
| `source_rules` | `team_id` | uuid FK | |
| | `kind` | text | `allow` or `block` (a team uses one kind, never both: the web tools reject both at once) |
| | `domain` | text | e.g. `who.int`, `gov.pk` |

### Research jobs

| Table | Column | Type | Notes |
|---|---|---|---|
| `research_jobs` | `id` | uuid PK | |
| | `team_id`, `user_id` | uuid FK | Team comes from the session, never from the request body |
| | `question` | text | Max 2,000 characters |
| | `title`, `assumptions` | text | From the planner; user may edit |
| | `status` | text | `awaiting_approval`, `queued`, `researching`, `writing`, `done`, `failed` (CHECK constraint) |
| | `error` | text | Human-readable reason when failed |
| | `budget_usd` | numeric(10,2) | Money cap for this job |
| | `cost_usd` | numeric(10,4) | Running total, updated after every model call |
| | `settings` | jsonb | Snapshot of limits and models used (for reproducing a run) |
| | `heartbeat_at` | timestamptz | Updated by the worker; a stale heartbeat means the worker died |
| | `created_at`, `approved_at`, `finished_at` | timestamptz | |
| `research_tasks` | `id` | uuid PK | One per sub-question |
| | `job_id`, `position` | | `UNIQUE (job_id, position)` |
| | `question`, `why` | text | |
| | `status` | text | `pending`, `running`, `done`, `failed` |
| | `summary`, `gaps`, `error` | text | |
| | `stats` | jsonb | searches, pages read, errors, submitted, kept, dropped by reason, resumes |
| | `transcript_key` | text | Object storage key of the full worker conversation (large; not in PostgreSQL) |
| `job_events` | `id` bigserial, `job_id`, `message`, `created_at` | | Progress log; also published to Redis for the live view |

### Evidence

| Table | Column | Type | Notes |
|---|---|---|---|
| `sources` | `id` | uuid PK | One web page used as evidence in one job |
| | `job_id`, `number` | | `UNIQUE (job_id, number)`; the number shown in the report |
| | `url`, `normalized_url` | text | `UNIQUE (job_id, normalized_url)` |
| | `title`, `retrieved_at` | | |
| | `content_hash` | text | Hash of the fetched text, to notice when a page changes later |
| `page_snapshots` | `source_id` | uuid PK/FK | |
| | `storage_key` | text | Object storage key of the fetched text (or PDF) |
| | `media_type`, `size_bytes` | | |
| `findings` | `id` | uuid PK | Only findings that **passed** the evidence check |
| | `task_id`, `source_id` | uuid FK | |
| | `claim`, `quote` | text | Quote max 600 characters |
| | `quote_checked` | boolean | False only for content that couldn't be checked |
| `finding_rejections` | `task_id`, `reason`, `url`, `quote` | | Optional: rejected findings, for evals and prompt tuning |

### Reports and cost

| Table | Column | Type | Notes |
|---|---|---|---|
| `reports` | `job_id` | uuid PK/FK | One report per job (a revision creates a new job linked to the old one) |
| | `markdown` | text | Body with `[n]` markers |
| | `coverage` | jsonb | statements, cited statements, share |
| | `warnings` | jsonb | No citations, low coverage, missing sub-questions, cut off |
| `report_citations` | `report_id`, `position`, `source_id`, `finding_id`, `cited_text` | | Which quote each `[n]` refers to; lets the UI highlight the exact quote |
| `model_calls` | `id`, `job_id`, `task_id`, `role` | | `role`: planner, researcher, writer |
| | `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `web_searches`, `web_fetches`, `cost_usd`, `stop_reason`, `latency_ms` | | One row per API call. The basis for cost reports and alerts |

## Indexes

```sql
CREATE INDEX ON research_jobs (team_id, created_at DESC);
CREATE INDEX ON research_jobs (status, heartbeat_at) WHERE status IN ('queued', 'researching', 'writing');
CREATE INDEX ON research_tasks (job_id, position);
CREATE INDEX ON job_events (job_id, id);
CREATE UNIQUE INDEX ON sources (job_id, normalized_url);
CREATE INDEX ON findings (source_id);
CREATE INDEX ON model_calls (job_id);
CREATE INDEX ON model_calls (created_at);                  -- monthly spend per team
-- Search the report library by text:
CREATE INDEX ON reports USING gin (to_tsvector('simple', markdown));
```

## Key queries

Start a job exactly once:

```sql
UPDATE research_jobs
SET status = 'queued', approved_at = now()
WHERE id = $1 AND team_id = $2 AND status = 'awaiting_approval'
RETURNING id;                       -- no row returned = already started, or not yours
```

Check the team's monthly budget before approving:

```sql
SELECT coalesce(sum(mc.cost_usd), 0) AS spent
FROM model_calls mc JOIN research_jobs j ON j.id = mc.job_id
WHERE j.team_id = $1 AND mc.created_at >= date_trunc('month', now());
```

Find jobs whose worker died:

```sql
UPDATE research_jobs
SET status = 'failed', error = 'Worker stopped responding', finished_at = now()
WHERE status IN ('queued', 'researching', 'writing') AND heartbeat_at < now() - interval '5 minutes';
```

Evidence for one report, in citation order:

```sql
SELECT s.number, s.url, s.title, f.claim, f.quote, f.quote_checked
FROM sources s JOIN findings f ON f.source_id = s.id
WHERE s.job_id = $1
ORDER BY s.number, f.id;
```

## Multi-tenant isolation

- `team_id` on `research_jobs`; child tables reach it through `job_id`. For row-level security, also store `team_id` on `sources`, `findings` and `job_events` (denormalised), so every policy is a simple column check.
- Enable `FORCE ROW LEVEL SECURITY` on every tenant table; the app sets `app.team_id` per transaction from the session; the app's database role can't bypass RLS.
- Object storage keys start with the team ID (`teams/{team_id}/jobs/{job_id}/...`), and the export service only signs URLs for the caller's team.
- A CI test tries to read another team's job, sources and transcripts, and expects nothing.

## Retention and deletion

| Data | Keep | Why |
|---|---|---|
| Reports, sources, findings | Until the user deletes them | They are the product |
| Page snapshots | 90 days by default (team setting) | Lets anyone re-check a citation even if the page changes; copyright and storage cost argue for not keeping them forever |
| Worker transcripts | 30 days | Debugging and building eval cases |
| Job events | 30 days after the job ends | Only useful while watching a job |
| Model call records | 13 months | Billing and cost analysis |

Deleting a job deletes its tasks, sources, findings, report, events and object storage files in one background job. Research questions can be sensitive (health, legal, business plans); treat them as personal data.

## MVP vs production

| | MVP | Production |
|---|---|---|
| Database | SQLite, one file | PostgreSQL with RLS |
| Teams, users, budgets | ❌ | ✅ |
| Transcripts | JSON column in `tasks` | Object storage, key in `research_tasks` |
| Page snapshots | Inside the transcript only | Separate objects, linked from `sources` |
| Cost | Job-level totals in `usage_json` | One `model_calls` row per call |
| Citations | JSON in `jobs.report_json` | `report_citations` table |
| Rejected findings | Counts only (`stats.dropped`) | Optional `finding_rejections` rows |
