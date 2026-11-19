# 2. Architecture

> A small web app with one background worker and one scheduler. The interesting part is not the infrastructure: it is the line between what the model is trusted to do (read and draft) and what code does (check, calculate, score, schedule).

## System overview

```mermaid
flowchart TB
    subgraph Client
        W[Web app<br/>Next.js]
        X[Browser extension<br/>send-this-post button]
        M[Job alert emails<br/>forwarded by the user]
    end

    subgraph Backend
        API[API<br/>FastAPI]
        Q[(Job queue)]
        WK[Analysis worker]
        SC[Scheduler<br/>daily reminders]
        CK[Checks and score<br/>pure functions]
    end

    subgraph Data
        DB[(PostgreSQL)]
    end

    subgraph External
        CL[Claude API]
        N[Email / push<br/>notifications]
    end

    W --> API
    X --> API
    M --> API
    API --> DB
    API --> Q
    Q --> WK
    WK --> CL
    WK --> CK
    CK --> DB
    SC --> DB
    SC --> N
    API --> CL
```

The API answers quickly and puts analyses on a queue, because one analysis takes 10–30 seconds. Follow-up drafts are short (a few seconds) and run inside the request. The scheduler runs once an hour, finds reminders that are due in each user's own time zone, and sends one notification per user.

## Components

| Component | Responsibility | Why this way |
|---|---|---|
| Web app | Profile editor, job list, analysis view, proposal editor, follow-ups | Everything the user decides happens here |
| Browser extension | Sends the text of the job page the user is looking at to the API | Gets posts in without scraping or platform passwords. The user opened the page; the extension only reads it when clicked |
| Email intake | A per-user address that receives forwarded job alert emails | Many platforms email new matching jobs. Forwarding is the user's choice and needs no platform access |
| API | Validation, profile, jobs, proposal edits, stages, follow-ups | Thin: rules live in the service layer so they can be tested without HTTP |
| Job queue + worker | Runs analyses in the background, retries network errors | A 20-second LLM call must not hold a web request open, and a crash must not lose the job |
| Checks and score | Quote checks, evidence checks, money floor, hours overlap, scam rules, proposal rules, the score formula | Pure functions with no I/O: fast to test, the same answer every time |
| Scheduler | Due reminders, digest emails, deleting old data | Date logic in one place, run on a timer |
| PostgreSQL | Users, profiles, jobs, analyses, proposals, follow-ups | Relational data with clear ownership; JSONB for the analysis document |
| Claude API | Two kinds of calls: the job analysis (with the proposal draft) and the follow-up draft | Reading messy posts and writing natural text are what the model is good at |

## Job lifecycle

A job has two independent states. **Status** says whether the AI has finished. **Stage** says where the freelancer is with it.

```mermaid
stateDiagram-v2
    [*] --> queued: post saved
    queued --> analyzing: worker picks it up
    analyzing --> ready: analysis checked and scored
    analyzing --> failed: refusal, cut-off, API error
    failed --> queued: retry
    ready --> [*]
```

```mermaid
stateDiagram-v2
    [*] --> new: analysis ready
    new --> sent: marked sent, no blocking flags
    new --> skipped
    skipped --> new: undo
    sent --> replied: reminders cancelled
    sent --> won
    sent --> lost
    replied --> won
    replied --> lost
    won --> [*]
    lost --> [*]
```

| Rule | Where it is enforced |
|---|---|
| A job can only be marked sent from `new`, when the analysis is `ready` and the proposal has no blocking flags | `service.mark_sent()` and a conditional `UPDATE ... WHERE stage = 'new' AND status = 'ready'` |
| Moving to `sent` only happens through "mark as sent", so the proposal is checked and reminders are created | `set_stage()` refuses `sent` |
| Leaving `sent` (replied, won, lost) cancels the pending reminders | Same transaction as the stage change |
| A sent proposal can't be edited | `_editable()` checks the stage |
| Analyses that were running when the server stopped are marked failed at startup | `fail_interrupted()`; in production the queue's visibility timeout does this |

## Request flow: one job post

```mermaid
sequenceDiagram
    participant F as Freelancer
    participant API as API
    participant W as Worker
    participant C as Claude (job analyst)
    participant K as Checks (code)

    F->>API: POST /api/jobs (post text, platform, client time zone)
    API->>API: profile exists? post length, link, time zone valid?
    API-->>F: 202 queued
    W->>W: load the post and the current profile (a snapshot is saved with the job)
    W->>C: cached block: instructions + profile<br/>message: post + today's date (structured output, streamed)
    C-->>W: requirements, budget, hours, red flags, questions, phrases, draft
    W->>K: check quotes, evidence IDs, budget numbers
    K->>K: money floor, hours overlap, deal-breakers, scam rules
    K->>K: score = skills + budget + hours + deal-breakers
    K->>K: proposal rules on the draft
    W->>API: save analysis, score, label, draft, flags (status ready)
    F->>API: GET /api/jobs/{id} (polling, or a server-sent event)
    F->>API: PUT proposal (edits), checked again
    F->>F: copies the proposal, applies on the platform
    F->>API: POST mark-sent, reminders scheduled
```

The profile is saved with each analysis. The IDs the model cites (K1, P2, A1) only make sense with the profile they came from; if the freelancer reorders their skills later, old analyses still show the right names.

## Getting job posts in

| Way in | MVP | Full product | Notes |
|---|---|---|---|
| Paste the post | ✅ | ✅ | Works with every platform, including WhatsApp groups and local boards |
| Browser extension button | | ✅ | Reads the open page's text when clicked. No background reading, no automatic clicks on the platform |
| Forwarded job alert emails | | ✅ | One address per user; only the email body is used; the user can stop forwarding at any time |
| Platform APIs | | Maybe | Only where a platform offers an official API for freelancers and its terms allow this use |
| Scraping, or logging in as the user | ❌ | ❌ | Against most platforms' terms, fragile, and needs stored passwords |

## The scoring pipeline

```mermaid
flowchart LR
    R[Model output<br/>facts + quotes] --> Q{Quote in<br/>the post?}
    Q -->|no| U[Shown, marked<br/>unverified,<br/>doesn't score]
    Q -->|yes| E{Evidence IDs<br/>in the profile?}
    E -->|unknown IDs| D[IDs dropped,<br/>flagged]
    E -->|none for a match| MS[Counted as missing]
    E -->|valid| S[Skills points]
    Q -->|budget| B[Numbers in the quote?<br/>USD? vs your floor]
    Q -->|hours| H[Overlap in code,<br/>real time zones]
    R --> AV[Deal-breakers:<br/>model hits with real quotes<br/>+ phrase search in code]
    P[Post text] --> RF[Scam rules<br/>regular expressions]
    S --> T[Score 0-100]
    B --> T
    H --> T
    AV --> T
    RF --> L[Label<br/>a scam sign means avoid]
    T --> L
```

The details of each check and the score formula are in [03-agents.md](03-agents.md#the-checks).

## Reminders

Reminder dates are created when the freelancer marks a proposal sent, using plain date arithmetic:

| Step | Rule |
|---|---|
| Base date | The day the freelancer says they sent it (today by default; up to 30 days back, never in the future) |
| Offsets | `FREELANCE_FOLLOW_UP_DAYS`, default 3 and 7 days; at most 3 reminders |
| Weekends | A reminder on Saturday or Sunday moves to Monday (can be turned off) |
| Clashes | Two reminders that land on the same Monday are kept a day apart |
| "Today" | The freelancer's date in their own time zone. A server in UTC is 5 hours behind Pakistan, so "today" at 1am in Karachi is still yesterday in UTC |
| Cancelling | Replied, won or lost cancels the reminders still pending |

In production the scheduler runs every hour and notifies users whose local morning has started and who have reminders due. In the MVP the "Follow-ups due" list is calculated when the page loads.

## Technology choices

| Choice | Alternatives | Why |
|---|---|---|
| Python + FastAPI | Node.js, Go | The checks are text processing and date math, which Python's standard library (`zoneinfo`, `re`, `unicodedata`) covers well. Pydantic validates both the profile and the model output |
| PostgreSQL | MongoDB, SQLite | Users, jobs and follow-ups are relational, with ownership rules and conditional updates. JSONB holds the analysis document. The MVP uses SQLite with the same shape |
| Structured outputs | Tool use, free text + parsing | The reply must match a schema; the API guarantees the shape, so code checks only the meaning |
| `zoneinfo` + `tzdata` | Offsets typed by the user ("GMT+5") | IANA time zones know daylight saving rules. `tzdata` pins the rules, so Windows and Linux give the same answer |
| A job queue (Redis + a worker, or a managed queue) | Threads in the API process | Survives restarts and deploys, retries with backoff. The MVP uses a thread and marks interrupted jobs failed at startup |
| Browser extension | Scraping | The user is in control of which pages are read |

## Scaling notes

- **The LLM is the main cost and the main wait.** Infrastructure stays small: one API instance and one worker handle thousands of users, because each analysis is one network call.
- **Prompt caching is per user.** The cached prefix is the instructions plus one user's profile. A user analysing several posts within 5 minutes reads it from the cache; different users don't share it. This is fine: the saving comes from the burst of posts one person reads in a sitting.
- **Rate limits.** Put a per-user limit on analyses (by plan) and a global limit on concurrent Claude calls, so one user pasting 200 posts can't use the whole account's rate limit.
- **The scheduler must be idempotent.** It can run twice (deploys, retries). Mark a notification as sent in the same transaction that selects it.
- **Old posts.** Job posts are only useful for a few weeks. Deleting posts for skipped and lost jobs after 90 days keeps the database small and holds less data about clients ([04-data-model.md](04-data-model.md#retention-and-deletion)).
