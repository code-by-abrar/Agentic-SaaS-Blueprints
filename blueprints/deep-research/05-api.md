# 5. API

Research is a **long-running job**, so the API is built around jobs, not chat messages: create a plan, approve it, follow progress, read the result.

| Group | Used by | Auth |
|---|---|---|
| **Job API** | Web app, browser extension, Slack app | Session (JWT) or team API key |
| **Webhooks (outgoing)** | Your systems, notified when a job ends | HMAC signature with a per-team secret |
| **Admin API** | Team admins | Session + `admin` role |

Every endpoint is scoped to the caller's team. The team comes from the credentials, never from a request field.

## Job API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/research` | Create a job and run the planner. Returns the plan (`awaiting_approval`). Nothing is searched yet |
| `POST` | `/v1/research/{id}/start` | Approve the plan, optionally with edited sub-questions and a budget. Returns `202` |
| `GET` | `/v1/research/{id}` | Status, plan, tasks, sources, report, warnings, cost |
| `GET` | `/v1/research/{id}/events` | **Server-Sent Events** stream of progress |
| `POST` | `/v1/research/{id}/cancel` | Stop starting new work; running researchers finish their current call |
| `POST` | `/v1/research/{id}/follow-up` | New job that reuses this job's evidence ("go deeper on section 3") |
| `GET` | `/v1/research/{id}/export?format=md\|pdf\|docx` | Download the report with its source list |
| `POST` | `/v1/research/{id}/share` | Create a read-only share link |
| `GET` | `/v1/research?status=&q=` | The team's report library, with full-text search |
| `DELETE` | `/v1/research/{id}` | Delete the job and everything stored for it |

### Create

```http
POST /v1/research
Authorization: Bearer eyJhbGciOi...
Idempotency-Key: 7d1c0f9e-...            # same key = same job; safe to retry
Content-Type: application/json

{"question": "How much has rooftop solar grown in Pakistan since 2022, and why?"}
```

```json
{
  "id": "4f0c2a8e-...",
  "status": "awaiting_approval",
  "title": "Rooftop solar growth in Pakistan since 2022",
  "assumptions": "Assuming 'rooftop solar' includes homes and small businesses.",
  "tasks": [
    {"position": 0, "question": "How much rooftop solar capacity was added in Pakistan each year from 2022 to 2026?"},
    {"position": 1, "question": "What drove the growth: prices, power tariffs, net metering rules?"},
    {"position": 2, "question": "What problems has fast growth caused for the grid and utilities?"}
  ],
  "estimate": {"max_searches": 15, "max_page_reads": 15, "cost_usd_range": [0.8, 3.0]}
}
```

### Approve

```http
POST /v1/research/4f0c2a8e-.../start
{"sub_questions": ["...", "..."], "budget_usd": 3.00}
```

- Leave out `sub_questions` to keep the planner's plan.
- The approval is one atomic state change, so a double click can't start (and bill) the job twice: the second call gets `409`.
- The team's monthly budget is checked here; if approving would exceed it, the call fails with `402`.

### Progress stream

`GET /v1/research/{id}/events` returns `text/event-stream`:

```text
event: status
data: {"status": "researching"}

event: task
data: {"position": 0, "status": "running"}

event: log
data: {"position": 0, "message": "Searched: rooftop solar capacity Pakistan 2025"}

event: log
data: {"position": 0, "message": "Read: https://www.example.gov.pk/energy/solar-statistics"}

event: task
data: {"position": 0, "status": "done", "stats": {"searches": 4, "pages_read": 3, "kept": 6, "dropped": 1}}

event: cost
data: {"cost_usd": 1.42}

event: status
data: {"status": "done"}
```

- Send a `Last-Event-ID` header to resume after a dropped connection; events are numbered from the job log.
- The stream ends after the final `status` event. The client then fetches the full job once.
- For the live log, the worker publishes each event to Redis and writes it to `job_events`; the SSE endpoint replays from the table, then follows Redis.

### Result

`GET /v1/research/{id}` when `done` (shortened):

```json
{
  "status": "done",
  "report": {
    "markdown": "# Rooftop solar growth in Pakistan since 2022\n\n## Key findings\n\n- Imports of solar panels rose sharply in 2024.[1][3]\n...",
    "coverage": {"statements": 31, "cited_statements": 26, "cited_share": 0.84},
    "citations": [{"number": 1, "url": "https://...", "cited_text": "..."}]
  },
  "sources": [
    {"number": 1, "url": "https://...", "title": "...", "findings": [
      {"claim": "...", "quote": "...", "quote_checked": true}
    ]}
  ],
  "warnings": [],
  "usage": {"model_calls": 8, "web_search_requests": 14, "cost_usd": 1.87}
}
```

### Errors

```json
{"error": {"code": "budget_exceeded", "message": "This team has used its research budget for November."}}
```

| HTTP | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Question too short or too long; too many sub-questions |
| 401 | `unauthorized` | Bad or expired credentials |
| 402 | `budget_exceeded` | Approving would exceed the team's monthly budget |
| 404 | `not_found` | Unknown job (or another team's: same answer) |
| 409 | `not_waiting` | Starting a job that already started or finished |
| 422 | `refused` | The model declined to plan or write about this question |
| 429 | `rate_limited` | Too many jobs at once for this team |
| 503 | `ai_unavailable` | Claude API down or rate-limited after retries |

A job that fails **after** approval is not an HTTP error: the job ends with `status: "failed"` and an `error` text (for example "No usable evidence was found, so no report was written").

## Outgoing webhooks

For teams that run research from their own systems:

```http
POST https://customer.example/hooks/research
X-Signature: sha256=9f2c...          # HMAC of the body with the team's webhook secret
Content-Type: application/json

{"event": "research.finished", "job_id": "4f0c2a8e-...", "status": "done", "cost_usd": 1.87}
```

Retry with backoff on non-2xx responses for 24 hours; include an event ID so receivers can de-duplicate.

## Admin API

| Method | Path | Purpose |
|---|---|---|
| `GET` `PUT` | `/v1/team/budget` | Monthly cap and default per-job budget |
| `GET` `PUT` | `/v1/team/source-rules` | Allowed or blocked domains |
| `GET` | `/v1/team/usage?from=&to=` | Spend by user, by day, by model |
| `GET` `POST` `DELETE` | `/v1/team/members` | Members and roles |
| `GET` `POST` `DELETE` | `/v1/team/api-keys` | Keys for programmatic access |

## OpenAPI excerpt

```yaml
paths:
  /v1/research/{id}/start:
    post:
      summary: Approve a plan and start research
      parameters:
        - { name: id, in: path, required: true, schema: { type: string, format: uuid } }
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                sub_questions:
                  type: array
                  maxItems: 8
                  items: { type: string, minLength: 5, maxLength: 500 }
                budget_usd: { type: number, minimum: 0.1, maximum: 50 }
      responses:
        "202": { description: Job queued }
        "402": { description: Team budget exceeded }
        "409": { description: Job already started or finished }
```

## MVP endpoints

The MVP ([`mvp/app/main.py`](mvp/app/main.py)) keeps it minimal and has **no authentication** ([SECURITY.md](../../SECURITY.md)):

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/research` | `{question}` → job with the plan (`awaiting_approval`), status `201` |
| `POST` | `/api/research/{id}/start` | `{sub_questions?}` → job (`queued`), status `202`. `409` if already started |
| `GET` | `/api/research/{id}` | Full job: status, tasks, events, sources, report, warnings, usage and estimated cost |
| `GET` | `/api/research/{id}/tasks/{position}/transcript` | One researcher's full conversation (searches, fetched pages, findings), for debugging |
| `GET` | `/api/research` | Last 50 jobs |
| `GET` | `/health` | Status and models |
| `GET` | `/` | Demo page |

Progress is polled (`GET /api/research/{id}` every 2 seconds) instead of streamed. Interactive docs are at `/docs` while the MVP runs.
