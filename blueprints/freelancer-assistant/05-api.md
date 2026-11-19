# 5. API

> A small REST API. Two things are unusual: creating a job returns **202** because the analysis runs in the background, and there is **no endpoint that sends anything** to a platform or a client. "Mark as sent" records what the freelancer did by hand.

All production endpoints are under `/v1`, need a signed-in user, and return errors as `{"error": {"code": "...", "message": "..."}}`. The MVP uses the paths in [MVP endpoints](#mvp-endpoints) with FastAPI's `{"detail": "..."}` errors.

## Profile

```http
PUT /v1/profile
Content-Type: application/json

{
  "name": "Hina Qureshi",
  "headline": "Full-stack developer: React and Django web apps for small businesses",
  "years_experience": 4,
  "skills": ["React", "TypeScript", "Django", "Python", "PostgreSQL"],
  "hourly_floor_usd": 20,
  "min_fixed_usd": 300,
  "timezone": "Asia/Karachi",
  "work_start": "14:00",
  "work_end": "23:00",
  "avoid": ["WordPress themes", "crypto trading bots"],
  "links": ["https://portfolio.example.com/hina"],
  "portfolio": [
    {"title": "Clinic booking dashboard", "summary": "React and Django app for a 3-doctor clinic...",
     "skills": ["React", "Django"], "link": "https://portfolio.example.com/hina/clinic-booking"}
  ],
  "explain_language": "roman-ur"
}
```

| Rule | Error |
|---|---|
| Unknown fields | 422 (a typo like `hourly_rate` must not be ignored silently) |
| At least one skill; duplicates ignoring case are merged | 422 if none |
| `timezone` is an IANA name (`Asia/Karachi`, not `PKT` or `GMT+5`) | 422 |
| `work_start`, `work_end` are `HH:MM`, not equal; `18:00`–`02:00` is a valid night shift | 422 |
| Links start with `http://` or `https://` | 422 |

Saving creates a new profile version. `GET /v1/profile` returns the current one; `GET /v1/profile/versions/{id}` returns the version an analysis used.

## Jobs

### Create

```http
POST /v1/jobs
Content-Type: application/json

{
  "post_text": "React + Django developer for a clinic booking dashboard ...",
  "source": "extension",
  "platform": "Upwork",
  "url": "https://www.upwork.com/jobs/~01example",
  "client_timezone": "America/New_York",
  "kind": "triage"
}
```

| Field | Required | Notes |
|---|---|---|
| `post_text` | Yes | Up to 20,000 characters (`FREELANCE_MAX_POST_CHARS`) |
| `source` | No | `paste` (default), `extension`, `email` |
| `platform`, `url` | No | Shown with the job. `url` must be http(s) |
| `client_timezone` | No | Used when the post names hours but no clear zone |
| `kind` | No | `triage` (score and flags only, cheap) or `full` (with proposal). Plans limit `full` |

Responses:

| Status | When |
|---|---|
| `202 Accepted` | Queued. Body: the job with `status: "queued"` |
| `200 OK` with `"duplicate": true` | The same post (by hash) was already analysed; nothing is charged |
| `409 no_profile` | Save a profile first: the assistant only claims what the profile says |
| `402 plan_limit` | No full analyses left this month |
| `422` | Empty post, too long, bad link, unknown time zone |

### Progress

Poll `GET /v1/jobs/{id}` every 2 seconds, or open `GET /v1/jobs/{id}/events` (server-sent events) for `status` changes. An analysis takes about 10–30 seconds.

### Result

`GET /v1/jobs/{id}` when `status` is `ready` (shortened):

```json
{
  "id": "job_4f1c2a9b7d10",
  "title": "React + Django clinic booking dashboard",
  "status": "ready",
  "stage": "new",
  "fit_score": 95,
  "fit_label": "strong",
  "analysis": {
    "fit_summary": "Yeh job aap ke clinic booking project se bohat milti hai. Sirf Twilio naya hai.",
    "breakdown": [
      {"part": "Skills", "points": 45.0, "max": 50, "reason": "5 of 6 requirements are a strong match."},
      {"part": "Budget", "points": 25, "max": 25, "reason": "The client's budget (up to $40/hr) reaches your floor of $20/hr."},
      {"part": "Working hours", "points": 15.0, "max": 15, "reason": "You overlap 4 hours with the client's 09:00-17:00 America/New_York; they need 3 (checked for 2026-11-19)."},
      {"part": "Deal-breakers", "points": 10.0, "max": 10, "reason": "Nothing from your 'won't take' list."}
    ],
    "requirements": [
      {"id": "R5", "skill": "Twilio SMS", "importance": "must", "quote": "SMS appointment reminders through Twilio",
       "quote_checked": true, "match": "partial", "ai_match": "partial", "evidence": ["P1"], "flags": [], "counted": true}
    ],
    "budget": {"type": "hourly", "min": 25, "max": 40, "currency": "USD", "verified": true,
               "status": "ok", "bid_range": [25, 40]},
    "red_flags": [],
    "required_phrases": [{"phrase": "Physio", "quote": "Start your proposal with the word \"Physio\"", "quote_checked": true}],
    "warnings": []
  },
  "proposal_text": "Physio clinics running four calendars in spreadsheets is the problem I solved ...",
  "proposal_flags": [],
  "proposal_edited": false,
  "can_mark_sent": true,
  "evidence_labels": {"K1": "React", "P1": "Clinic booking dashboard"},
  "follow_ups": [],
  "usage": {"model_calls": 1, "input_tokens": 3000, "output_tokens": 1500, "cost_usd": 0.042}
}
```

Every claim carries its check result (`quote_checked`, `verified`, `flags`), so the UI can show what was trusted and what wasn't. `ai_match` keeps the model's answer when code changed it.

## The proposal

```http
PUT /v1/jobs/{id}/proposal
Content-Type: application/json

{"text": "Physio clinics running four calendars ...", "base_version": 3}
```

Returns the job with fresh `proposal_flags`. Every save is checked against the **current** profile. `base_version` (production only) protects against two tabs overwriting each other: a stale version returns `409 stale`.

| Flag | Blocking |
|---|---|
| `empty`, `too_long`, `placeholder`, `unknown_link`, `years_overstated`, `missing_phrase` | Yes |
| `price_in_text` | No |

## Outcome

```http
POST /v1/jobs/{id}/mark-sent
{"sent_on": "2026-11-19"}
```

The freelancer applied on the platform themselves. `sent_on` defaults to today in their time zone, may be up to 30 days back, never in the future. The response lists the reminders that were created. `409 blocking_flags` if the proposal still has a blocking flag; `409 already_sent` if the job isn't `new`.

```http
POST /v1/jobs/{id}/stage
{"stage": "replied"}
```

Allowed moves: `new → skipped`, `skipped → new`, `sent → replied | won | lost`, `replied → won | lost`. `sent` is refused here (`422 use_mark_sent`) so the proposal is always checked first. Leaving `sent` cancels pending reminders.

`DELETE /v1/jobs/{id}` removes the post, analyses, proposal and reminders. `204`, or `404`.

## Follow-ups

| Endpoint | What it does |
|---|---|
| `GET /v1/follow-ups/due` | `{"today": "2026-11-23", "due": [{"job_id": "...", "number": 1, "total": 2, "due_on": "2026-11-23", "title": "...", "sent_on": "2026-11-19"}]}` for jobs still in `sent` |
| `POST /v1/jobs/{id}/follow-ups/{n}/draft` | One short Claude call; returns the reminder with `draft_text` and `draft_flags` |
| `PATCH /v1/jobs/{id}/follow-ups/{n}` | `{"text": "..."}` saves and checks an edit; `{"status": "done"}` or `"skipped"` closes it. `done` with a blocking flag in the draft returns `409` |
| `GET /v1/calendar/{token}.ics` | Pending reminders as a calendar feed. The token is random, per user, and can be reset |

## Errors

| Code | Status | Meaning |
|---|---|---|
| `no_profile` | 409 | No profile saved yet |
| `bad_profile` | 409 | The saved profile no longer validates (after an app upgrade); open and save it again |
| `empty_post`, `too_long`, `bad_url`, `bad_timezone` | 422 | Fix the input |
| `plan_limit` | 402 | Monthly full-analysis limit reached |
| `not_found` | 404 | Unknown job or reminder (also for another user's job, never 403, so IDs can't be probed) |
| `not_ready` | 409 | The analysis hasn't finished |
| `already_sent` | 409 | The proposal is frozen |
| `blocking_flags` | 409 | Fix the marked problems first |
| `bad_date` | 422 | Sent date in the future or more than 30 days back |
| `use_mark_sent`, `bad_stage` | 422, 409 | Not an allowed stage move |
| `not_failed`, `not_pending` | 409 | Retry only failed analyses; draft only open reminders |
| `refused` | 422 | Claude declined the request (for a job, the job becomes `failed` with this message) |
| Claude rate limit | 503 | Try again in a minute |
| Claude unreachable or 5xx | 502 | Try again |

A failed background analysis doesn't return an HTTP error: the job's `status` becomes `failed` and `error` explains why, so the UI can offer **Retry**.

## Notifications

There are no outgoing webhooks to platforms. The only things the product sends are to the freelancer:

| Notification | When | Channel |
|---|---|---|
| Reminders due | Once in the user's local morning, one message for all due reminders | Email or push |
| Digest of strong fits | Daily, if the user saves posts with the extension | Email |
| Plan limit close | At 80% of full analyses | In app |

## OpenAPI excerpt

```yaml
paths:
  /v1/jobs:
    post:
      summary: Save a job post and queue its analysis
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              required: [post_text]
              properties:
                post_text: {type: string, maxLength: 20000}
                source: {type: string, enum: [paste, extension, email]}
                platform: {type: string, maxLength: 40}
                url: {type: string, format: uri}
                client_timezone: {type: string, example: America/New_York}
                kind: {type: string, enum: [triage, full], default: full}
      responses:
        "202": {description: Queued}
        "200": {description: Duplicate of an existing job}
        "402": {description: Plan limit reached}
        "409": {description: No profile}
        "422": {description: Invalid input}
  /v1/jobs/{id}/mark-sent:
    post:
      summary: Record that the freelancer applied on the platform; schedule reminders
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                sent_on: {type: string, format: date}
      responses:
        "200": {description: The job with its reminders}
        "409": {description: Blocking flags, or already sent}
        "422": {description: Date in the future or too far back}
```

## MVP endpoints

| Method | Path | Notes |
|---|---|---|
| `GET` | `/health` | Model and follow-up days; works without an API key |
| `GET`, `PUT` | `/api/profile` | The single profile |
| `GET` | `/api/samples`, `/api/samples/{name}` | Sample posts and profile; only files in `samples/`, by name |
| `POST` | `/api/jobs` | `post_text`, `platform`, `url`, `client_timezone`. Always a full analysis |
| `GET` | `/api/jobs`, `/api/jobs/{id}` | List and detail |
| `POST` | `/api/jobs/{id}/retry` | Failed analyses only |
| `PUT` | `/api/jobs/{id}/proposal` | `{"text": "..."}` |
| `POST` | `/api/jobs/{id}/mark-sent` | `{"sent_on": "YYYY-MM-DD" or null}` |
| `POST` | `/api/jobs/{id}/stage` | `{"stage": "..."}` |
| `DELETE` | `/api/jobs/{id}` | Job and everything about it |
| `GET` | `/api/follow-ups/due` | Due today or overdue |
| `POST` | `/api/jobs/{id}/follow-ups/{n}/draft` | Claude drafts the follow-up |
| `PATCH` | `/api/jobs/{id}/follow-ups/{n}` | `{"text": ...}` and/or `{"status": "done" or "skipped"}` |
