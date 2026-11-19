# AI Meeting Assistant

> An assistant that turns a meeting recording or transcript into notes people can act on: a summary, the decisions made, and action items with an owner and a due date. Each item is linked to the exact words in the transcript, checked by code, and approved by a person before anyone relies on it.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting and stores data in a local SQLite file. Recording people without their agreement is illegal in many places, so get everyone's consent before you record or upload a meeting. AI notes can miss things, get names wrong or misread who agreed to what, so a person must review action items before they are shared. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real users.

| Quick Facts | |
|---|---|
| Category | Popular |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1–2 weeks · Full product: 3–4 months |
| Core stack | FastAPI · PostgreSQL · object storage · job queue · faster-whisper (speech-to-text) · Claude API · Next.js |
| Key concepts | Speech-to-text pipeline, structured outputs, evidence checks on AI output, human review, background jobs, privacy by default |
| Monetization | Per-seat monthly plans with a quota of meeting hours, plus a free tier |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Teams spend hours in meetings, and the outcome lives in someone's memory or in scattered notes. Writing proper minutes is tedious, so it is often skipped.
- When minutes are skipped, tasks get lost. A week later nobody is sure who agreed to do what, or by when.
- AI note takers help, but they also invent tasks nobody agreed to, give them to the wrong person, and make it hard to check where a line came from.
- Many meetings in Pakistan mix Urdu and English, happen in person or over WhatsApp voice notes, and are too sensitive to send the audio to yet another cloud service.

## The solution

An assistant that:

1. **Accepts what you have:** a recording (MP3, M4A, WAV, a WhatsApp voice note) or a transcript exported from Zoom, Teams or Google Meet.
2. **Transcribes audio on your own server** with an open-source speech model (faster-whisper). The audio never goes to the LLM provider, and it is deleted as soon as it is transcribed.
3. **Writes structured notes in one Claude call:** summary, topics, decisions, action items and open questions, as JSON that must match a schema.
4. **Backs every decision and action item with evidence.** Each one cites numbered transcript segments and quotes them. Code checks that the quote is really there, that the owner is a real attendee, and that the due date is a real date.
5. **Lets a person decide.** The reviewer accepts, edits or rejects each action item and adds any the AI missed. The AI's original proposal is kept next to the edit, which becomes eval data.
6. **Exports the minutes** as Markdown. The full product also sends a recap email and pushes accepted tasks to a task tracker.

```mermaid
flowchart LR
    U[Uploader] -->|recording or transcript<br/>+ consent| API[API]
    API --> STT[Speech-to-text<br/>faster-whisper, on your server]
    API -->|transcript file| T
    STT --> T[(Transcript<br/>numbered segments)]
    T --> N[Notes writer<br/>Claude, structured output]
    N --> C[Checks<br/>code: quotes, owners, dates]
    C --> R[Review<br/>a person accepts, edits, rejects]
    R --> E[Minutes and tasks]
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000> and upload one of the sample transcripts in [`mvp/samples/`](mvp/samples/). No audio is needed to try it. The first audio upload downloads the speech model (about 500 MB for the default `small` model). Details: [`mvp/README.md`](mvp/README.md).

Writing the notes for a one-hour meeting costs roughly **$0.10 to $0.25** on Claude Opus 5.5. Transcription runs on your own CPU and has no per-minute fee ([07-cost.md](07-cost.md)).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Users, features, user stories, what's out of scope and why, market, pricing |
| 2 | [Architecture](02-architecture.md) | Components, meeting lifecycle, speech-to-text options, speaker names, the checks pipeline |
| 3 | [Agents](03-agents.md) | Why this is one structured call and not an agent, the prompt, what code checks, model settings, prompt injection |
| 4 | [Data model](04-data-model.md) | Meetings, recordings, segments, action items and their review history; retention and deletion |
| 5 | [API](05-api.md) | Upload with pre-signed URLs, progress, review endpoints, webhooks, exports |
| 6 | [Deployment](06-deployment.md) | One server with CPU transcription, and a cloud setup with GPU workers |
| 7 | [Cost](07-cost.md) | Cost per meeting hour, CPU vs GPU transcription, how to cut it |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Consent and privacy, invented tasks, wrong owners, transcription errors, how to measure note quality |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| Speech-to-text on your own server; the LLM only sees text | Audio is the most sensitive data here (voices, side conversations) and the biggest file. Open-source Whisper runs on a CPU, has no per-minute fee and keeps audio in-house. Choose a hosted speech API when you need real-time captions or speaker labels ([02-architecture.md](02-architecture.md#speech-to-text-options)) |
| One structured-output call, not an agent | The task is fully specified: transcript in, notes out. There are no tools to call and nothing to explore. One call is cheaper, faster and easier to test ([03-agents.md](03-agents.md#why-not-an-agent)) |
| Every decision and action item quotes the transcript, and code checks the quote | Invented tasks are the worst failure of a note taker. Segment IDs make each item checkable in one click, and the quote check catches made-up evidence ([03-agents.md](03-agents.md#the-checks)) |
| One owner per task, and only a real attendee or speaker | "The team" owns nothing. An owner the model guessed is cleared and shown to the reviewer as a suggestion |
| Relative deadlines are resolved against a meeting date the user gives | "By Friday" means nothing without knowing which week. No meeting date means no due date, only the words that were said |
| A person reviews before anything is shared | Action items change people's work. The AI drafts and a person approves. Edits are stored next to the AI's original, so every review improves the eval set |
| Consent at upload; audio deleted after transcription | Recording laws differ by country. The product asks for consent every time and keeps the least data it needs ([09-risks-evals.md](09-risks-evals.md)) |
| Background jobs that retry from the last good step | Transcribing an hour of audio takes minutes. If the notes step fails, a retry reuses the transcript instead of transcribing again |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
