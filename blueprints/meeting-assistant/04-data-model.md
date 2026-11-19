# 4. Data Model

The production design uses PostgreSQL for everything except audio, which lives in encrypted object storage and is deleted after transcription by default. The MVP uses three SQLite tables ([MVP vs production](#mvp-vs-production)).

## Entity relationships

```mermaid
erDiagram
    WORKSPACE ||--o{ MEMBERSHIP : has
    USER ||--o{ MEMBERSHIP : has
    WORKSPACE ||--o{ MEETING : owns
    MEETING ||--o{ MEETING_ACCESS : "visible to"
    USER ||--o{ MEETING_ACCESS : sees
    MEETING ||--o| RECORDING : "has (until deleted)"
    MEETING ||--o{ SEGMENT : "transcript"
    MEETING ||--o{ SPEAKER : "voices"
    SPEAKER |o--o| USER : "mapped to"
    MEETING ||--o{ NOTES_VERSION : "notes"
    MEETING ||--o{ ACTION_ITEM : has
    ACTION_ITEM ||--o{ ACTION_ITEM_EVENT : "review history"
    USER |o--o{ ACTION_ITEM : owns
    MEETING ||--o{ CONSENT : "recorded for"
    MEETING ||--o{ JOB : "processing"

    MEETING {
        uuid id PK
        uuid workspace_id FK
        text title
        date meeting_date
        text source_kind "audio | transcript | bot"
        text status
        text language
        text notes_language
        numeric duration_seconds
        jsonb usage
    }
    SEGMENT {
        uuid meeting_id FK
        text segment_id "S1, S2, ..."
        int position
        numeric start_s
        numeric end_s
        uuid speaker_id FK
        text text
    }
    ACTION_ITEM {
        uuid id PK
        uuid meeting_id FK
        text task
        uuid owner_user_id FK
        text owner_name
        date due_date
        text due_text
        jsonb segment_ids
        text quote
        bool quote_checked
        jsonb flags
        text status "needs_review | accepted | rejected | done"
        text source "ai | reviewer"
        jsonb ai_proposal
    }
```

## Tables

### Workspaces and people

| Table | Key columns | Notes |
|---|---|---|
| `workspaces` | `id`, `name`, `plan`, `retention_days`, `keep_audio` (default false), `consent_text` | Retention and audio rules are workspace settings, enforced by a scheduled job |
| `users` | `id`, `email`, `name` | |
| `memberships` | `workspace_id`, `user_id`, `role` (`admin`, `member`) | |
| `meeting_access` | `meeting_id`, `user_id`, `can_edit` | A meeting is visible only to invited people (by default, the attendees on the calendar invite) |

### Meetings and transcripts

| Table | Key columns | Notes |
|---|---|---|
| `meetings` | `id`, `workspace_id`, `title`, `meeting_date`, `source_kind`, `status`, `language`, `notes_language`, `duration_seconds`, `error`, `usage` (jsonb), `created_by` | `status`: `uploading`, `queued`, `transcribing`, `summarizing`, `review`, `shared`, `failed` |
| `recordings` | `meeting_id`, `storage_key`, `bytes`, `content_type`, `sha256`, `deleted_at` | The row stays after the file is deleted, as proof of when it was deleted |
| `consents` | `meeting_id`, `confirmed_by`, `confirmed_at`, `method` (`upload_checkbox`, `bot_announcement`), `text_shown` | What the uploader confirmed, word for word |
| `speakers` | `id`, `meeting_id`, `label` (`Speaker 1`, or a name from the platform), `user_id` | A person maps diarization labels to users once per meeting |
| `segments` | `meeting_id`, `segment_id`, `position`, `start_s`, `end_s`, `speaker_id`, `text` | Primary key `(meeting_id, segment_id)`. Segment IDs never change after transcription, because notes cite them |
| `jobs` | `id`, `meeting_id`, `kind` (`transcribe`, `write_notes`), `status`, `attempts`, `error`, `started_at`, `finished_at` | One row per attempt. Shows where time and failures go |

### Notes and action items

| Table | Key columns | Notes |
|---|---|---|
| `notes_versions` | `id`, `meeting_id`, `version`, `title`, `summary`, `topics`, `decisions`, `open_questions` (jsonb), `model`, `prompt_version`, `created_at` | A new version on each re-run, so a better prompt never silently overwrites reviewed notes |
| `action_items` | see the diagram | `owner_user_id` is set when the owner is a workspace member; `owner_name` covers outside people (a supplier, a client) |
| `action_item_events` | `id`, `action_item_id`, `actor_id`, `kind` (`accepted`, `rejected`, `edited`, `reopened`, `done`), `before`, `after` (jsonb), `at` | The full review history. Together with `ai_proposal`, this is the eval data ([09-risks-evals.md](09-risks-evals.md)) |

`ai_proposal` stores exactly what the model returned for the item, before the checks and before any edit. It is written once and never updated.

## Indexes

| Index | Used by |
|---|---|
| `meetings (workspace_id, created_at DESC)` | The meeting list |
| `meetings (status) WHERE status IN ('queued','transcribing','summarizing')` | Finding stuck jobs |
| `segments (meeting_id, position)` | Loading a transcript in order |
| `action_items (owner_user_id, status, due_date)` | "My open action items" across meetings |
| `action_items (meeting_id, position)` | The review screen |
| GIN on `to_tsvector(segments.text)` | Full-text search across meetings |
| `recordings (deleted_at) WHERE deleted_at IS NULL` | The audio clean-up job |

## Key queries

Open action items for one person, across meetings, oldest deadline first:

```sql
SELECT a.id, a.task, a.due_date, m.title, m.meeting_date
FROM action_items a
JOIN meetings m ON m.id = a.meeting_id
WHERE m.workspace_id = $1
  AND a.owner_user_id = $2
  AND a.status = 'accepted'
ORDER BY a.due_date NULLS LAST, m.meeting_date;
```

Meetings that still need review:

```sql
SELECT m.id, m.title, count(*) AS items_to_review
FROM meetings m
JOIN action_items a ON a.meeting_id = m.id AND a.status = 'needs_review'
WHERE m.workspace_id = $1 AND m.status = 'review'
GROUP BY m.id
ORDER BY min(m.created_at);
```

How often reviewers change the AI's owner (an eval signal):

```sql
SELECT count(*) FILTER (WHERE a.ai_proposal->>'owner' IS DISTINCT FROM a.owner_name)::float / count(*) AS owner_change_rate
FROM action_items a
WHERE a.source = 'ai' AND a.status IN ('accepted', 'done');
```

Recordings that should already be gone:

```sql
SELECT r.meeting_id, r.storage_key
FROM recordings r
JOIN meetings m ON m.id = r.meeting_id
JOIN workspaces w ON w.id = m.workspace_id
WHERE r.deleted_at IS NULL
  AND m.status NOT IN ('uploading', 'queued', 'transcribing')
  AND (NOT w.keep_audio OR m.created_at < now() - make_interval(days => w.retention_days));
```

## Multi-tenant isolation

- Every table has `workspace_id`, directly or through `meeting_id`. PostgreSQL row-level security policies filter on the workspace from the session (`SET app.workspace_id`), so a missing `WHERE` clause can't leak another team's meetings.
- Inside a workspace, `meeting_access` decides who sees a meeting. A one-to-one HR conversation and an all-hands meeting should not have the same audience.
- Object storage keys start with the workspace ID, and workers get short-lived, per-object credentials.

## Retention and deletion

| Data | Default | Why |
|---|---|---|
| Audio | Deleted right after transcription | The most sensitive data, rarely needed again |
| Transcript segments | Kept for the workspace's `retention_days` (for example 365) | Needed to check items and for search |
| Approved minutes and action items | Kept with the transcript | The useful record |
| `ai_proposal` and review events | Kept, or anonymized for evals after the retention period | Eval data |

Deleting a meeting deletes the recording file, segments, notes, action items and events in one transaction (plus the storage object). It is permanent and recorded in the audit log, without the content. A participant who asks for their data can be shown every meeting where they appear as a speaker or an owner.

## MVP vs production

| Production | MVP (`mvp/app/db.py`) |
|---|---|
| Workspaces, users, memberships, access | None (local demo, no login) |
| `meetings`, `recordings`, `consents` | One `meetings` table: `consent_at` records the confirmation; `audio_path` is cleared when the file is deleted |
| `segments`, `speakers` | `segments` with a plain `speaker` text column |
| `notes_versions` | `notes_json` on the meeting (one version) |
| `action_items` + `action_item_events` | `action_items` with `ai_json` (the original proposal), `edited` and `reviewed_at`, but no event history |
| `jobs` | `status`, `progress` and `error` on the meeting |
| PostgreSQL + row-level security, object storage | SQLite file and a local `data/uploads/` folder |
