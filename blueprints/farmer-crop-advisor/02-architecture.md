# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph Farmers
        WA[WhatsApp<br/>photos · voice notes · text]
        WEB[Web page<br/>MVP channel]
    end

    subgraph Edge
        WH[WhatsApp webhook<br/>verify signature, ack fast]
        Q[[Queue<br/>per-farmer order]]
    end

    subgraph Core
        MEDIA[Media worker<br/>download · check · resize · strip EXIF]
        STT[Speech-to-text<br/>voice notes]
        AG[Advisor agent<br/>Claude vision + tools]
        RULES[Advice rules<br/>confidence gate · refer_always · dose filter]
        API[FastAPI]
    end

    subgraph Data
        PG[(PostgreSQL<br/>farmers, cases, messages, guide)]
        OBJ[(Object storage<br/>photos, private)]
    end

    subgraph People
        EXP[Expert console<br/>review queue]
        ED[Guide editor]
    end

    WA --> WH --> Q --> MEDIA
    WEB --> API --> MEDIA
    MEDIA --> OBJ
    Q --> STT --> AG
    MEDIA --> AG
    AG <--> RULES
    AG <--> PG
    RULES --> PG
    EXP <--> API
    ED --> PG
    API -->|expert answer| WA
```

## Components

| Component | Responsibility | Notes |
|---|---|---|
| WhatsApp webhook | Receive messages and media IDs, verify the signature, acknowledge within seconds | Never call the model inside the webhook request; put the job on a queue |
| Queue | One farmer's messages are handled in order | Farmers often send three photos and a voice note in quick succession; group them (see below) |
| Media worker | Download the photo from the WhatsApp media URL, check it's a real image, rotate, strip metadata, resize, store | Same rules as `mvp/app/photos.py` |
| Speech-to-text | Turn voice notes into text for the agent | See [Voice notes](#voice-notes) |
| Advisor agent | Look at the photos, match against the guide, record a diagnosis, reply | One agent, three tools ([03-agents.md](03-agents.md)) |
| Advice rules | Decide what the farmer may be told, from the diagnosis and the guide | Pure code, no model. Versioned with the guide |
| Expert console | Queue of cases to review, answer, correct the diagnosis | The human in the loop. Needs logins, roles and audit |
| Guide editor | Write and review guide entries per region and season | Every change is versioned; cases record which guide version they used |
| PostgreSQL | Farmers, conversations, messages, cases, reviews, guide versions | [04-data-model.md](04-data-model.md) |
| Object storage | Photos | Private bucket, short-lived signed URLs for the expert console |

## Message flow

```mermaid
sequenceDiagram
    participant F as Farmer (WhatsApp)
    participant W as Webhook
    participant Q as Queue
    participant M as Media worker
    participant A as Agent
    participant R as Advice rules
    participant E as Expert

    F->>W: photo 1, photo 2, "wheat leaves turning yellow"
    W-->>F: (200 OK to WhatsApp, nothing shown)
    W->>Q: enqueue (farmer_id, message ids)
    Q->>Q: wait ~20 s for more parts from the same farmer
    Q->>M: fetch + check + clean photos
    M->>A: photos (stored) + text
    A->>A: get_crop_guide(wheat)
    A->>R: record_diagnosis(wheat-yellow-rust, medium)
    R-->>A: card: first steps, treatment held, expert review
    A-->>F: short reply + card (as WhatsApp text)
    R->>E: case in queue (urgent first)
    E-->>F: expert answer (via the same chat)
```

**Grouping parts of one question.** A farmer rarely sends one tidy message. Wait a short time (for example 20 seconds after the last part) before starting the agent, and treat everything received in that window as one turn. Without this, the agent answers the first photo before the second one arrives.

**Replies outside WhatsApp's customer-service window.** WhatsApp allows free-form replies only for a limited time after the farmer's last message; after that, a business-initiated message needs an approved template. Expert answers often arrive later, so plan an approved template such as "An expert has answered your question. Reply 'answer' to see it." Check the current WhatsApp Business rules for your provider.

## Photo pipeline

| Step | Why |
|---|---|
| Check the bytes are a real JPEG/PNG/WebP (not the file name) | Uploads can be anything |
| Refuse huge pixel counts before decoding | "Decompression bomb" images can exhaust memory |
| Rotate using EXIF orientation, then drop all metadata | Phones save sideways photos with a rotation flag; metadata has GPS and device details |
| Resize to a long edge of ~1,500 px, re-encode as JPEG | Image tokens grow with pixel area ([07-cost.md](07-cost.md)); disease spots are still clearly visible at this size |
| Hash (SHA-256) | The same photo sent twice is stored once and doesn't cost twice |
| Store in private object storage | Photos can show people, houses and land; treat them as personal data |
| Quality hints (optional, cheap) | A blur/darkness check in code can ask for a new photo before spending a model call |

If location is useful (district-level outbreak alerts), **ask the farmer for their district once**, instead of keeping the photo's GPS. District is enough for agronomy and much less sensitive.

## Voice notes

Many farmers prefer to speak. A voice note like "this is wheat, the leaves have been turning yellow for ten days, and I watered it too" carries the crop, the timeline and context the photo can't show.

- Transcribe with an open-source Whisper-style model (self-hosted, or a hosted API). Major languages such as Urdu work; regional languages vary, so measure on real recordings.
- Pass the transcript to the agent as text, marked as a transcript. Keep the audio for experts.
- Transcription errors matter less here than in money apps, because the photo is the main evidence and the agent asks when something is unclear.

## Technology choices

| Choice | Picked | Why / alternatives |
|---|---|---|
| Vision + reasoning | Claude (vision input, tool use) | One model reads the photo, compares with the guide, asks questions and writes in the farmer's language. Alternative: a small image classifier first (see below) |
| Image classifier as a pre-filter | Not in v1 | A model trained on lab-style photos (single leaf, plain background) often does worse on real field photos. Worth adding later as a second opinion, once you have your own labelled field photos |
| Backend | FastAPI (Python) | Same as the other blueprints; Pillow for images |
| Database | PostgreSQL | Cases, reviews and guide versions are relational |
| Photo storage | S3-compatible object storage | Cheap, private, lifecycle rules for retention |
| Channel | WhatsApp Business API via a provider | Where farmers already are |
| Expert console | Simple web app | Experts work at a desk or on a laptop in the field office |

## Scaling notes

- **Seasonal peaks.** Disease pressure is seasonal (rust in late winter, cotton pests in summer). Expect traffic, and expert workload, to multiply for a few weeks. Plan expert rosters, not just servers.
- **The queue protects you** from bursts: the webhook stays fast, and the number of agent workers sets how many model calls run at once (and your API rate limits).
- **Experts are the bottleneck.** If the queue grows, the fix is in the guide and the rules (fewer unnecessary escalations), and in tools for experts (templates, batch answers for the same outbreak), not in more servers.
- **Cache hits.** System prompt and tools are identical for every farmer, so they are cached across conversations while traffic is steady.
