# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph Channels
        WA[WhatsApp Business API<br/>text + voice notes]
        WEB[Web / PWA<br/>chat + ledger screens]
    end

    subgraph Backend
        GW[Webhook + API<br/>FastAPI]
        Q[[Job queue]]
        STT[Speech-to-text<br/>multilingual]
        AG[Ledger agent<br/>Claude + tools]
        RULES[Ledger rules<br/>pure functions]
        REM[Reminder service]
        SUM[Daily summary job]
    end

    DB[(PostgreSQL<br/>ledger, customers,<br/>conversations)]
    OBJ[(Object storage<br/>voice notes, exports)]

    WA --> GW
    WEB --> GW
    GW --> Q
    Q --> STT --> AG
    Q --> AG
    AG --> RULES --> DB
    AG --> REM
    REM -->|draft or approved template| WA
    SUM --> DB
    SUM --> WA
    STT --> OBJ
```

## Components

| Component | Responsibility | Notes |
|---|---|---|
| Webhook + API | Receives WhatsApp webhooks and web requests, verifies signatures, identifies the shop by phone number | Must return within a few seconds; real work goes to the queue |
| Job queue | Runs each incoming message in order **per shop** | Ordering matters: "Ahmed 500" then "no, it was 400" must run in sequence |
| Speech-to-text | Converts voice notes (often accented or in a local language) to text | Keep the transcript with the entry for audit |
| Ledger agent | Understands the message, calls tools, writes the reply | Same loop as the MVP ([03-agents.md](03-agents.md)) |
| Ledger rules | Limits, duplicates, confirmations, corrections | Pure functions, unit tested; the only path to write an entry |
| Reminder service | Builds reminder text, enforces cooldowns and opt-in, sends approved templates | WhatsApp requires pre-approved templates for business-initiated messages |
| Daily summary job | Evening summary per shop: today's credit, payments, total outstanding | Plain code, no LLM needed |
| PostgreSQL | Customers, append-only entries, reminders, conversations | Row-level security per shop |

## Message flow

```mermaid
sequenceDiagram
    participant S as Shopkeeper (WhatsApp)
    participant W as Webhook
    participant Q as Queue (per shop)
    participant A as Agent
    participant M as Claude
    participant D as Database

    S->>W: "Ahmed paid back 300"
    W->>W: verify signature, find shop by phone
    W->>Q: enqueue (shop_id, message_id)
    W-->>S: 200 OK (no reply yet)
    Q->>A: process message
    A->>M: history + tools
    M-->>A: find_customer("Ahmed")
    A->>D: fuzzy match
    D-->>A: 2 matches
    A->>M: tool result
    M-->>A: "Which Ahmed? The one on street 3 or the milkman?"
    A->>S: reply via WhatsApp API
    S->>W: "the milkman"
    Note over Q,D: next message: record_entry -> rules -> INSERT
```

The WhatsApp `message_id` is stored with every processed message. WhatsApp can deliver the same webhook more than once, so a repeated `message_id` is ignored. This is a different problem from the shopkeeper sending the same text twice, which the duplicate rule handles.

## Voice notes

Many shopkeepers prefer voice to typing. The pipeline:

1. Download the audio from WhatsApp (it expires, so do it immediately) and store it.
2. Transcribe with a speech-to-text model that handles the shopkeeper's language. Options: a hosted API, or a self-hosted open-source model (Whisper-family) on a GPU or a fast CPU.
3. Pass the transcript to the agent as text, marked as a voice transcript, so the prompt can be more careful with numbers ("fifteen" vs "fifty" are easy to mishear).
4. Reply with the transcript included: *"Heard: 'Bilal, fifteen hundred of groceries'. Rs 1,500 saved."* The shopkeeper can catch a mishearing immediately.

Numbers are the risky part of speech-to-text. Two safeguards: echo the amount back in every reply, and keep the confirmation threshold lower for voice entries than for typed ones.

## Technology choices

| Need | Choice | Why | Alternatives |
|---|---|---|---|
| API | FastAPI (Python) | Simple, async, same as the MVP | Django, Node.js |
| Database | PostgreSQL | Transactions, constraints, row-level security, cheap to run | MySQL; SQLite only for a single shop |
| Queue | Redis + a worker (RQ, Celery, Arq) or Postgres-based queue | Per-shop ordering, retries | Cloud queues (SQS) |
| LLM | Claude via the Messages API, manual tool loop | Strong at informal and multilingual text and tool use; loop is small enough to own | A framework; not needed at this size |
| Speech-to-text | Hosted multilingual API, or self-hosted Whisper-family | Quality on accented speech varies, so test on real notes first | — |
| Messaging | WhatsApp Business API through a provider | Where shopkeepers already are | SMS (costly, no voice), a native app (install friction) |
| Web app | A small PWA | Works on low-end Android, no app store needed | React Native, Flutter |

## Scaling notes

- Load is tiny per shop (tens of messages a day) but spiky: evenings and month-end. The queue smooths it.
- One shop's messages must be processed in order; different shops run in parallel. Partition the queue by `shop_id`.
- The ledger grows forever but slowly. A shop with 50 entries a day writes about 18,000 rows a year. PostgreSQL handles millions of shops' worth with ordinary indexes.
- Cost, not compute, is the scaling limit. See [07-cost.md](07-cost.md).
