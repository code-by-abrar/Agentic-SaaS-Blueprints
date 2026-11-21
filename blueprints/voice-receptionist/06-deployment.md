# 6. Deployment

Two stages. First the browser widget on one server: the MVP's shape plus HTTPS, a login for the front desk and PostgreSQL. Then a real phone line, where streaming audio and the latency budget shape the design. The agent loop, the tools and the checks are the same in both.

## Option A: one server with Docker Compose

Good for the browser widget and a handful of businesses.

```mermaid
flowchart LR
    C[Callers<br/>browser widget] -->|HTTPS| CD[Caddy<br/>TLS, upload size limit]
    F[Front desk<br/>staff login] -->|HTTPS| CD
    CD --> API[Receptionist API<br/>FastAPI + faster-whisper on CPU]
    API --> PG[(PostgreSQL<br/>calls, holds, bookings)]
    API -->|text only| CL[Claude API]
    API --> V[(Volume<br/>speech model)]
```

| Item | Suggestion | Why |
|---|---|---|
| Server | 4 vCPU, 8 GB RAM, 40 GB disk | faster-whisper `small` (int8) needs about 1 GB of RAM; the rest is the API and PostgreSQL |
| HTTPS | Required, not optional | Browsers only allow the microphone on `https://` pages (and on `localhost`, which is why the MVP works locally) |
| API processes | **One** per server, until the per-call lock moves into the database | The MVP's per-call lock is in memory. Two processes could run two turns of the same call at once. Use `pg_advisory_lock` on the call id before running several |
| Speech-to-text | One clip at a time per API process, on the CPU | A clip is a few seconds of speech; transcription takes about as long again on a small CPU. Measure it on your server: the MVP shows `stt_ms` under every reply |
| Backups | Nightly `pg_dump` to another provider, encrypted, kept 14 days | Bookings are the business's records. Voice clips are never backed up: they are deleted after transcription |

```yaml
# docker-compose.prod.yml (sketch)
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile", "caddy-data:/data"]
  api:
    build: .
    command: uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000 --workers 1
    env_file: .env
    volumes: ["models:/app/state/models"]
    depends_on: [postgres]
  postgres:
    image: postgres:17
    volumes: ["pg-data:/var/lib/postgresql/data"]
    env_file: .env.postgres
volumes: {caddy-data: {}, pg-data: {}, models: {}}
```

The browser widget is a public page, so it needs the limits the MVP leaves out: calls per IP per hour, concurrent calls per business, and a monthly cap on calls per plan. Without them, anyone can spend the business's API credits.

## Option B: a phone line

```mermaid
flowchart TB
    P[Caller's phone] --> TP[Telephony provider<br/>or SIP trunk]
    TP -->|webhook, signed| API[Receptionist API<br/>call records, front desk]
    TP <-->|audio over WebSocket| VG[Voice gateway<br/>one live call per connection]
    VG --> STT[Streaming speech-to-text<br/>end-of-speech detection]
    VG --> TTS[Text-to-speech<br/>sentence by sentence]
    VG -->|one turn = text| AG[Agent service<br/>Claude + tools + checks]
    AG --> CL[Claude API]
    AG --> PG[(PostgreSQL<br/>advisory lock per business and day)]
    API --> PG
    AG -.-> Q[[Notification queue]] -.-> SMS[SMS or WhatsApp<br/>confirmations, reminders]
```

| Piece | Setting | Why |
|---|---|---|
| Telephony provider | A number per business location, incoming calls sent to `POST /v1/phone/incoming`, signature checked on every webhook | An unsigned webhook lets anyone create fake calls |
| Voice gateway | Holds the WebSocket for the whole call, so it stays on one server (sticky routing). Runs speech-to-text and text-to-speech streams, detects end of speech, stops playback when the caller talks over the reply | The model is only called once per turn; everything between turns is audio plumbing |
| Agent service | Stateless: loads the call from the database, runs one turn, saves it. Per-call lock in the database | Any copy can answer any turn; scale on CPU and request rate |
| Speech services | Streaming speech-to-text with partial results, and a text-to-speech voice that sounds good in both Urdu and English | Batch Whisper on a CPU is too slow for a phone. Test Urdu quality yourself before choosing; it varies a lot between services |
| Region | Run the voice gateway and the agent service close to the telephony provider's media servers | Every network hop adds to the silence the caller hears |
| Claude client | One long-lived SDK client per process | Reuses the HTTPS connection, which saves a handshake on every turn |
| Database | PostgreSQL with row-level security per business; `pg_advisory_xact_lock` per business and day around holds ([04-data-model.md](04-data-model.md#key-queries)) | The capacity check and the insert must not interleave between two calls |
| Notifications | A queue and a worker for SMS or WhatsApp messages; retries with a limit | A slow SMS provider must never delay a reply to a caller |
| Secrets | Claude API key, telephony credentials and database password in a secrets manager | Never in images or environment files in the repository |

### When something fails during a call

| Failure | What the caller hears | How |
|---|---|---|
| The Claude API errors or rate limits during a turn | "Sorry, I'm having a technical problem. Could you say that again?" | The MVP does this already, and keeps any hold or booking the turn made |
| The Claude API fails twice in a row in one call | "I'll ask someone from the workshop to call you back" | Create a callback automatically from the call's phone number (`caller_number`), then end the call politely |
| The agent service is down or too slow (no reply within a few seconds) | The call is forwarded to the business's own number | The voice gateway transfers the call. If the gateway itself is down, configure the provider to forward or take a voicemail when the webhook fails |
| Speech-to-text hears nothing | "Sorry, I didn't get that. Could you say it again?" | Counted per call; after three in a row, offer a callback |

The rule: a caller should never hear silence or a dropped call because of the AI. Forwarding to a person is always the last step.

## CI/CD

| Stage | What runs |
|---|---|
| Pull request | `pytest` (offline: scripted Claude responses, fake speech-to-text), the SDK contract tests, Docker build, and every business file in the repository loaded with `parse_business` |
| Main branch | Build and push images; deploy to staging |
| Staging | The scripted call set ([09-risks-evals.md](09-risks-evals.md)) on the real model; block the release if a booking is wrong, a confirmation happens without a yes, or a price check fails more often than before |
| Production | Rolling deploy. The voice gateway drains: it stops taking new calls and waits for live calls to end (at most a few minutes) before it stops |

Prompt, model and effort changes go through the same pipeline as code. So do business-file changes: a new price changes the system prompt, which also means the first call after the change writes a new prompt cache entry.

## Configuration per environment

| Setting | Local | Staging | Production |
|---|---|---|---|
| `RECEPTION_MODEL` | `claude-opus-5-5` | Same as production | What the eval set and the cost per call chose ([07-cost.md](07-cost.md#which-model)) |
| `RECEPTION_EFFORT` | `low` | Same as production | `low` unless evals show wrong services or dates |
| `RECEPTION_WHISPER_MODEL` | `small` (or `tiny` for a quick try) | Browser widget: same as production | Browser widget: `small` on CPU or `large-v3` on a GPU. Phone: a streaming service instead |
| `RECEPTION_KEEP_AUDIO` | `false` | `false` | `false` (recordings are a separate, opt-in feature with a spoken notice) |
| `RECEPTION_HOLD_MINUTES` | `10` | `10` | `10`; shorter if a busy business sees bays blocked by abandoned calls |
| Business file | The sample workshop | A test business with a test phone number | Each real business, reviewed by its owner |
| Phone number | None (browser only) | A test number that only the team calls | The business's real number, with forwarding on failure |

## Going live with a business

Before a business's number is switched over:

1. **The owner reviews the business file**: every service, duration, price, price note, opening hours with breaks, closed dates for the next months, number of bays, notice time and policies. The receptionist will say exactly this, and nothing else.
2. **Run the test calls** from the eval set with this business's file: a booking, a booking on a full day, a Friday booking across the prayer break, a cancellation, a price question, a question it must not answer (parts prices), a complaint, a caller who asks for a person, Urdu, Roman Urdu and English.
3. **Staff learn the front desk**: where callbacks appear, how to mark them done, how to book or cancel by hand.
4. **Set up forwarding** to the business's own number for failures, and decide whether calls also forward when the caller asks for a person during opening hours.
5. **Switch over at a quiet time**, and read every transcript of the first week.

## Going live checklist

- [ ] Login for the front desk and admin; every endpoint filters by business; row-level security on
- [ ] HTTPS everywhere; telephony webhooks verified by signature
- [ ] The greeting says it is an AI; recording notice if calls are recorded; the rules on call recording, AI disclosure and storing phone numbers checked for each country you operate in
- [ ] Forwarding to a person when the service or the Claude API is down, tested by actually stopping the service
- [ ] Limits: turns per call, concurrent calls per business, calls per IP for the widget, monthly calls per plan
- [ ] Spending limit and alerts on the Claude API account; cost per call logged and watched
- [ ] Eval set passes on the production model, effort and prompt, in every language you support
- [ ] A daily check that no time slot has more bookings than bays (it should always return nothing)
- [ ] Voice clips deleted after transcription; call histories deleted after the review window; retention jobs tested
- [ ] SMS or WhatsApp confirmation after each booking and cancellation, with the booking code
- [ ] Logs mask phone numbers and don't store transcript text outside the database
- [ ] A customer's request to delete their data works end to end (bookings' personal fields, callbacks, transcripts)
- [ ] Incident plan: who is told, and how, if call data leaks or wrong bookings pile up
