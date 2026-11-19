# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph Clients
        W[Web app<br/>Next.js]
        M[Mobile recorder<br/>later]
        BOT[Meeting bot<br/>joins online calls]
    end

    subgraph Backend
        API[API<br/>FastAPI]
        Q[(Job queue<br/>Redis or SQS)]
        STT[Speech-to-text workers<br/>faster-whisper, CPU or GPU]
        NW[Notes workers<br/>Claude API calls + checks]
        INT[Integrations<br/>calendar, email, task trackers]
    end

    subgraph Data
        DB[(PostgreSQL<br/>meetings, segments, notes, action items)]
        S3[(Object storage<br/>audio, encrypted, auto-delete)]
    end

    W & M -->|upload via pre-signed URL| S3
    W & M --> API
    BOT -->|audio| S3
    API --> DB
    API --> Q
    Q --> STT
    STT -->|reads audio| S3
    STT -->|segments| DB
    STT -->|transcript ready| Q
    Q --> NW
    NW -->|transcript text only| CLAUDE[Claude API]
    NW --> DB
    API --> INT
    INT -->|accepted tasks, recaps| EXT[Email, chat, task trackers]
```

Two kinds of workers do the heavy lifting. **Speech-to-text workers** are CPU- or GPU-bound and slow (minutes per meeting). **Notes workers** wait on one API call per meeting. They scale differently, so they are separate queues and separate processes.

## Components

| Component | Responsibility | Notes |
|---|---|---|
| Web app | Upload, progress, review screen, transcript viewer, search | Never inserts transcript text as HTML |
| API | Auth, meetings, review actions, exports, webhooks | Stateless; issues pre-signed upload URLs so large files skip the API servers |
| Object storage | Audio and video files | Encrypted at rest; a lifecycle rule deletes audio after transcription (or after N days if the team keeps it) |
| Job queue | `transcribe` and `write_notes` jobs | At-least-once delivery, so jobs are idempotent (they replace a meeting's segments or notes, never append twice) |
| Speech-to-text workers | Audio to timed text with faster-whisper; voice activity detection; optional speaker labels | Load the model once per process; one job per GPU or per CPU worker |
| Notes workers | One structured-output Claude call per meeting, then the checks | Record tokens and cost per meeting |
| Integrations | Calendar (to know attendees and the meeting date), meeting bot, recap emails, task tracker sync | Only accepted items leave the system |
| PostgreSQL | Everything except audio | Row-level security by workspace |

## Meeting lifecycle

```mermaid
stateDiagram-v2
    [*] --> uploading
    uploading --> queued: upload complete + consent recorded
    queued --> transcribing: audio
    queued --> summarizing: transcript file
    transcribing --> summarizing: segments saved, audio deleted
    summarizing --> review: notes checked and saved
    review --> shared: reviewer shares minutes
    transcribing --> failed
    summarizing --> failed
    failed --> queued: retry (resumes from the last finished step)
    review --> [*]
    shared --> [*]
```

Two rules make failures cheap:

1. **Resume from the last finished step.** Segments are saved before the notes step starts. If the Claude call fails (no API key, rate limit, outage), a retry goes straight to `summarizing` and never transcribes again.
2. **Nothing stays "running" forever.** When a worker dies, its job becomes visible on the queue again after a timeout. In the MVP, which has no queue, the server marks running jobs as failed when it starts.

## Request flow: one meeting

```mermaid
sequenceDiagram
    participant U as Uploader
    participant API
    participant S3 as Object storage
    participant STT as Speech-to-text worker
    participant NW as Notes worker
    participant C as Claude API

    U->>API: POST /v1/meetings {title, date, attendees, consent}
    API-->>U: meeting id + pre-signed upload URL
    U->>S3: PUT audio file
    U->>API: POST /v1/meetings/{id}/uploaded
    API->>STT: job: transcribe
    STT->>S3: read audio
    STT->>STT: voice activity detection, transcribe, number segments
    STT->>API: save segments; delete audio
    API->>NW: job: write_notes
    NW->>C: transcript (numbered segments) + meeting details, structured output
    C-->>NW: JSON notes (streamed)
    NW->>NW: checks: quotes, owners, due dates -> flags
    NW->>API: save notes; status = review
    API-->>U: event: notes ready
    U->>API: accept / edit / reject action items
    U->>API: share minutes
```

## Speech-to-text options

| Option | Good | Not so good | Choose when |
|---|---|---|---|
| **faster-whisper on your own CPU** (MVP default) | No per-minute fee; audio never leaves your server; works offline after the model download | Slower (several minutes per hour of audio); no speaker names; the model must be downloaded once | Privacy matters, volume is low or medium, no GPU |
| faster-whisper on a GPU | Many times faster; can run the larger, more accurate models | GPU cost, even when idle unless it scales to zero | Volume is high, or you need `large-v3` accuracy |
| Hosted speech-to-text API | Speaker labels, real-time streaming, no servers to run | A per-minute fee; the audio goes to another company | Real-time captions, or speaker labels without running your own model |
| Transcripts from the meeting platform | Speaker names included; no transcription cost | Only for meetings on that platform; needs an integration or a manual export | Most of your meetings are online on one platform |

Whisper model sizes (faster-whisper downloads them on first use):

| Model | Parameters | Download (approx.) | Use it for |
|---|---|---|---|
| `tiny` / `base` | 39M / 74M | 75 MB / 145 MB | Quick tests; clear English audio |
| `small` (MVP default) | 244M | ~500 MB | A good balance on a CPU; decent for Urdu and mixed speech |
| `medium` | 769M | ~1.5 GB | Better accuracy on accents and Urdu, about 3× slower than `small` |
| `large-v3` | 1.55B | ~3 GB | Best accuracy; use a GPU |

The `distil-*` models are faster but English-only, so they don't suit Urdu meetings.

## Speaker names

Whisper writes down *what* was said, not *who* said it. Owners for action items need names, so there are four ways to get them, from best to simplest:

| Source | How | Quality |
|---|---|---|
| Separate audio per participant | A meeting bot records each participant's track; each track is transcribed separately | Best: names come from the meeting platform |
| Platform transcript | Teams writes `<v Name>` voice tags in WebVTT; Zoom writes `Name: words` lines | Very good for online meetings |
| Speaker diarization | A diarization model (for example pyannote) labels "Speaker 1, Speaker 2"; a person maps labels to names once | Good with clean audio; struggles with overlapping speech |
| Attendee list (MVP) | The uploader lists attendees; the notes writer uses names spoken in the meeting ("Sara, can you…") and code accepts only listed names | Simple; depends on people being named aloud |

## The checks pipeline

```mermaid
flowchart LR
    P[Model's proposal<br/>task, owner, due date,<br/>segments, quote] --> E{Quote in the<br/>cited segments?}
    E -->|no| F1[flag: quote not found]
    E -->|yes, or in a<br/>neighbouring segment| O{Owner is one known<br/>attendee or speaker?}
    F1 --> O
    O -->|no| F2[clear owner<br/>flag + keep suggestion]
    O -->|yes| D{Due date real,<br/>after the meeting,<br/>within a year?}
    F2 --> D
    D -->|no| F3[clear date, keep the words said]
    D -->|yes| R[Review screen]
    F3 --> R
```

Checks never delete an item. They clear doubtful fields and add flags, so the reviewer sees what the AI suggested and why it wasn't trusted. Details in [03-agents.md](03-agents.md#the-checks).

## Technology choices

| Choice | Why | Alternatives |
|---|---|---|
| FastAPI | Simple, typed, async-ready; matches the other blueprints | Django (more built in), Node.js |
| PostgreSQL | Relational data with clear ownership; full-text search; pgvector for semantic search later | MySQL; a document store gives up easy joins for "open tasks per person" |
| Object storage (S3-compatible) | Large files, encryption, lifecycle deletion rules | Local disk (MVP only) |
| Redis or SQS queue | Long jobs need retries and visibility timeouts | Celery, Dramatiq or RQ on top of Redis |
| faster-whisper | Open source (MIT), CTranslate2 backend, runs well on CPU with int8; bundles audio decoding | OpenAI's reference `whisper` package (needs PyTorch, slower on CPU), whisper.cpp |
| Claude Opus 5.5 with structured outputs | Strong on long, messy transcripts and mixed languages; the API guarantees the JSON matches the schema | Sonnet 5.5 or Haiku 5.5 after evals ([07-cost.md](07-cost.md)) |

## Scaling notes

- **Transcription dominates compute.** Scale speech-to-text workers on queue depth, separately from the API. On GPUs, batch several meetings per worker.
- **The notes step is one API call per meeting,** so it scales with API rate limits, not servers. Keep a few notes workers and back off on rate-limit errors.
- **Upload straight to storage.** Pre-signed URLs keep 200 MB files away from API servers and their timeouts.
- **Long meetings:** a 3-hour transcript fits easily in Claude's context window, but cost and attention grow with length. The MVP caps transcript size; the full product splits very long meetings by topic and merges the notes ([03-agents.md](03-agents.md#long-meetings)).
- **Storage stays small** when audio is deleted after transcription: a one-hour transcript is about 50 KB of text.
