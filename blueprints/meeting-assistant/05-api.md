# 5. API

The production API is versioned under `/v1`, authenticated with a session cookie (web app) or a workspace API key (integrations), and scoped to one workspace. The MVP's smaller API is at the [end of this page](#mvp-endpoints).

| Method | Path | What it does |
|---|---|---|
| `POST` | `/v1/meetings` | Create a meeting (details + consent) and get a pre-signed upload URL |
| `POST` | `/v1/meetings/{id}/uploaded` | Tell the API the upload finished; queues processing |
| `POST` | `/v1/meetings/import` | Create a meeting from a platform transcript (`.vtt`, `.srt`, `.txt`) sent in the body |
| `GET` | `/v1/meetings` | List meetings the caller can see (filters: status, date range, attendee) |
| `GET` | `/v1/meetings/{id}` | Meeting, notes, action items and review state |
| `GET` | `/v1/meetings/{id}/transcript` | Segments, paginated |
| `GET` | `/v1/meetings/{id}/events` | Progress as server-sent events |
| `POST` | `/v1/meetings/{id}/retry` | Retry a failed meeting from its last finished step |
| `PATCH` | `/v1/meetings/{id}/action-items/{item_id}` | Accept, reject, edit, reopen, mark done |
| `POST` | `/v1/meetings/{id}/action-items` | Add an item the AI missed |
| `POST` | `/v1/meetings/{id}/share` | Share the reviewed minutes (email, chat, task tracker) |
| `GET` | `/v1/meetings/{id}/export?format=md\|pdf\|docx` | Download the minutes |
| `DELETE` | `/v1/meetings/{id}` | Delete the meeting, transcript, notes and any audio |
| `GET` | `/v1/action-items?owner=me&status=accepted` | Open action items across meetings |
| `POST` | `/v1/search` | Search transcripts and notes |

## Upload

Large recordings go straight from the browser to object storage, never through the API servers.

```mermaid
sequenceDiagram
    participant B as Browser
    participant API
    participant S3 as Object storage
    B->>API: POST /v1/meetings {title, meeting_date, attendees, language, consent}
    API-->>B: 201 {id, upload: {url, fields, expires_in: 900, max_bytes}}
    B->>S3: PUT file (pre-signed, size and type limited)
    B->>API: POST /v1/meetings/{id}/uploaded
    API->>API: check the object exists, size, type (by content, not file name)
    API-->>B: 202 {status: "queued"}
```

### Create

```http
POST /v1/meetings
Content-Type: application/json

{
  "title": "Weekly product sync",
  "meeting_date": "2026-11-23",
  "attendees": ["Ayesha Khan", "Bilal Raza", "Sara Malik"],
  "language": "auto",
  "notes_language": "en",
  "consent": {"confirmed": true, "text_shown": "Everyone in this meeting agreed to it being recorded and transcribed."},
  "file": {"name": "sync.m4a", "bytes": 41234567, "content_type": "audio/mp4"}
}
```

- `consent.confirmed` must be `true`, or the request fails with `422`. The exact text shown is stored with the meeting.
- `attendees` can be workspace members (by user ID) or plain names (outside people).
- `meeting_date` is optional, but without it deadlines stay as words ("by Friday") and never become dates.

### Response

```json
{
  "id": "mtg_7c1e9a40b2d3",
  "status": "uploading",
  "upload": {
    "url": "https://storage.example.com/...",
    "fields": {"key": "ws_19/mtg_7c1e9a40b2d3/recording", "policy": "...", "signature": "..."},
    "expires_in": 900,
    "max_bytes": 209715200
  }
}
```

## Progress

`GET /v1/meetings/{id}/events` streams server-sent events until the meeting reaches `review` or `failed`:

```text
event: status
data: {"status": "transcribing", "progress": 0.42}

event: status
data: {"status": "summarizing"}

event: status
data: {"status": "review", "action_items": 4, "flags": 1}
```

Clients that can't hold a connection open poll `GET /v1/meetings/{id}` every few seconds instead (the MVP does this).

## Result

```json
{
  "id": "mtg_7c1e9a40b2d3",
  "status": "review",
  "title": "Weekly product sync",
  "meeting_date": "2026-11-23",
  "duration_seconds": 3412,
  "notes": {
    "summary": "The team moved the mug designer launch to 8 December...",
    "topics": [{"title": "Checkout timeouts", "summary": "...", "segments": ["S2"]}],
    "decisions": [{"decision": "Move the launch to 8 December", "segments": ["S6"], "quote": "Okay, decided. Launch moves to the eighth.", "quote_checked": true, "flags": []}],
    "open_questions": [{"question": "Free delivery over Rs 3,000 for the launch?", "segments": ["S13", "S14"]}]
  },
  "action_items": [
    {
      "id": "ai_31",
      "task": "Fix the mobile wallet checkout timeout",
      "owner": {"user_id": "usr_8", "name": "Bilal Raza"},
      "due_date": "2026-11-26",
      "due_text": "by Thursday",
      "segments": ["S2"],
      "quote": "I can have the fix tested and live by Thursday.",
      "quote_checked": true,
      "flags": [],
      "status": "needs_review",
      "ai_proposal": {"owner": "Bilal", "due_date": "2026-11-26", "...": "..."}
    }
  ],
  "warnings": [],
  "usage": {"input_tokens": 15210, "output_tokens": 4380, "cost_usd": 0.148}
}
```

## Review

```http
PATCH /v1/meetings/mtg_7c1e9a40b2d3/action-items/ai_31
Content-Type: application/json

{"status": "accepted", "owner": {"user_id": "usr_8"}, "due_date": "2026-11-27"}
```

| Field | Rules |
|---|---|
| `status` | `needs_review`, `accepted`, `rejected`, `done` |
| `task` | 1 to 500 characters |
| `owner` | A workspace member (`user_id`) or an outside person (`name`). The reviewer may pick anyone; the "known attendee" rule applies only to the AI |
| `due_date` | `YYYY-MM-DD` or empty |

Every change writes an `action_item_events` row with the old and new values. Items can only be reviewed once the meeting is in `review`; earlier, the API returns `409`.

## Errors

| Status | When | Body `code` |
|---|---|---|
| `400` | Malformed request | `bad_request` |
| `401` / `403` | Not signed in, or no access to this meeting | `unauthorized`, `forbidden` |
| `404` | Unknown meeting or item (also used when the caller has no access, to avoid leaking IDs) | `not_found` |
| `409` | Wrong state: reviewing before notes are ready, retrying a meeting that didn't fail, retrying after the recording was deleted | `not_ready`, `not_failed`, `nothing_to_retry` |
| `413` | File larger than the plan allows | `too_large` |
| `415` | Not a supported audio, video or transcript format | `unsupported_type` |
| `422` | Missing consent, invalid date, transcript too long, unreadable transcript | `consent_required`, `invalid_field`, `too_long`, `bad_transcript` |
| `429` | Too many uploads, or the monthly hours quota is used up | `rate_limited`, `quota_exceeded` |

A meeting whose processing fails is not an HTTP error: the meeting's `status` becomes `failed` with a readable `error` ("Could not read this audio file", "Claude API error (529). Please try again.").

## Outgoing webhooks

| Event | When | Payload |
|---|---|---|
| `meeting.notes_ready` | Notes saved, meeting in `review` | Meeting ID, title, counts |
| `meeting.failed` | Processing failed | Meeting ID, error |
| `action_item.accepted` | A reviewer accepts an item | Item (task, owner, due date, link to the meeting) |
| `action_item.done` | An item is marked done | Item ID |
| `meeting.deleted` | A meeting is deleted | Meeting ID only |

Webhooks are signed (HMAC-SHA256 of the body with a per-endpoint secret, in a `Signature` header with a timestamp), retried with backoff, and never carry transcript text: receivers fetch details with their API key. Only accepted items are sent, never AI drafts.

## OpenAPI excerpt

```yaml
paths:
  /v1/meetings/{id}/action-items/{item_id}:
    patch:
      summary: Review an action item
      parameters:
        - {name: id, in: path, required: true, schema: {type: string}}
        - {name: item_id, in: path, required: true, schema: {type: string}}
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              additionalProperties: false
              properties:
                status: {type: string, enum: [needs_review, accepted, rejected, done]}
                task: {type: string, minLength: 1, maxLength: 500}
                owner:
                  type: object
                  properties:
                    user_id: {type: string}
                    name: {type: string, maxLength: 80}
                due_date: {type: string, pattern: '^(\d{4}-\d{2}-\d{2})?$'}
      responses:
        '200': {description: The updated action item}
        '404': {description: Unknown meeting or item}
        '409': {description: Notes are not ready yet}
        '422': {description: Invalid value}
```

## MVP endpoints

The MVP ([`mvp/app/main.py`](mvp/app/main.py)) has no login and takes the file in the same request (multipart form) instead of a pre-signed URL.

| Method | Path | Notes |
|---|---|---|
| `GET` | `/health` | Model names; whether the speech model is loaded yet |
| `POST` | `/api/meetings` | Multipart form: `file`, `consent` (must be `true`), `title`, `meeting_date`, `attendees` (comma-separated), `language` (`auto`, `en`, `ur`, …), `notes_language` (`en`, `roman-ur`, `ur`, `same`). Returns `202` |
| `GET` | `/api/meetings` | List, with the number of items still to review |
| `GET` | `/api/meetings/{id}` | Meeting, segments, notes, action items with flag messages, usage |
| `POST` | `/api/meetings/{id}/retry` | Failed meetings only |
| `PATCH` | `/api/meetings/{id}/action-items/{item_id}` | JSON: any of `task`, `owner`, `due_date`, `status` |
| `POST` | `/api/meetings/{id}/action-items` | JSON: `task`, `owner`, `due_date` |
| `GET` | `/api/meetings/{id}/export.md` | Markdown minutes |
| `DELETE` | `/api/meetings/{id}` | Deletes everything, including stored audio |
| `GET` | `/` | Demo page |
