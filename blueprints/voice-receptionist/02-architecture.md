# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph Callers
        B[Browser widget<br/>hold to talk]
        P[Phone line<br/>full product]
    end
    subgraph Voice[Voice layer]
        STT[Speech-to-text]
        TTS[Text-to-speech]
    end
    subgraph App[Receptionist service]
        API[Call API<br/>one turn at a time]
        AG[Agent loop<br/>Claude + tools]
        TL[Tools<br/>booking rules in code]
        CK[Reply checks]
    end
    DB[(PostgreSQL<br/>calls, holds, bookings, callbacks)]
    BF[Business file<br/>services, hours, bays]
    FD[Front desk app]
    N[SMS or WhatsApp<br/>full product]

    B --> API
    P --> STT --> API
    API --> AG
    AG <--> TL
    TL <--> DB
    BF --> TL
    AG --> CK --> API
    API --> TTS --> P
    API -->|text| B
    DB --> FD
    TL -.-> N
```

## Components

| Component | What it does | MVP | Full product |
|---|---|---|---|
| Caller channel | Gets the caller's voice in and the reply out | Browser page: `MediaRecorder` clip per turn, `speechSynthesis` voice | Phone number via a SIP trunk or telephony provider, streamed audio over a WebSocket |
| Speech-to-text | Turns a caller turn into text | faster-whisper `small` on CPU, one clip at a time | Streaming speech-to-text with end-of-speech detection; self-hosted on a GPU or a hosted service |
| Call API | Starts and ends calls, takes one turn at a time per call | FastAPI, per-call lock | Same, plus a WebSocket per live phone call |
| Agent loop | Sends the call so far to Claude, runs the tools it asks for, loops until there is a reply | `app/agent.py` | Same, streaming the reply sentence by sentence into text-to-speech |
| Tools | Find slots, hold, confirm, look up, cancel, request a callback, end the call | `app/tools.py` over SQLite | Same, over PostgreSQL, plus notifications |
| Business rules | Hours, breaks, closed dates, bays, notice, booking window | `app/business.py`, read from a JSON file | Edited in the admin app, versioned |
| Reply checks | Stop invented prices, long replies and empty replies from being spoken | `ReceptionAgent.check_reply` | Same, plus checks on dates and times said out loud |
| Front desk | Day sheet, callbacks, call log | A tab in the same page | Staff web/mobile app with logins |

## One call, end to end

```mermaid
sequenceDiagram
    participant C as Caller
    participant API as Call API
    participant S as Speech-to-text
    participant A as Agent loop
    participant M as Claude
    participant T as Tools
    participant D as Database

    C->>API: start call
    API-->>C: fixed greeting, says it is an AI
    C->>API: voice clip - oil change tomorrow morning
    API->>S: transcribe on this server
    S-->>API: text
    API->>A: history + caller text
    A->>M: tools, rules, call so far
    M-->>A: tool_use find_slots
    A->>T: find_slots oil_change, Tuesday
    T->>D: busy intervals for the day
    T-->>A: 09:00, 09:30, 10:00 ...
    A->>M: tool result
    M-->>A: reply text
    A->>A: reply checks
    A-->>API: reply, tools used, cost
    API-->>C: spoken reply
    Note over C,D: next turns - details, hold_slot, read back, caller says yes, confirm_booking
```

Each caller turn is one HTTP request in the MVP. The server keeps the full Messages API history for the call (thinking blocks included), so the browser only sends the new words.

## The latency budget

On a phone, silence feels broken after about a second and a half. A turn in the MVP is: speech-to-text, then one or more model requests, then speech. The numbers below are **targets and rough ranges to measure, not benchmarks**. The MVP shows the real speech-to-text and Claude time of every turn under each reply.

| Step | MVP (browser, one clip per turn) | Full product (phone, streaming) | How to shrink it |
|---|---|---|---|
| Caller stops talking → audio sent | When they release the button | 300–700 ms of silence detection | Tune end-of-speech detection; shorter is snappier but cuts people off |
| Speech-to-text | Seconds on a CPU with `small`, depends on the CPU | Partial text arrives while the caller speaks | GPU, a smaller model, or a streaming service |
| Model, turn without tools | One request | First tokens stream into text-to-speech | Low effort, a faster model, short replies, prompt caching |
| Model, turn with a tool | Two requests (tool call, then reply) | Same, with a short filler line while the tool runs | Put stable facts in the prompt so fewer turns need a tool |
| Text-to-speech | Instant (browser voice) | First audio from the first sentence | Stream sentence by sentence, never wait for the whole reply |

Design consequences:

- **The greeting is fixed text.** The first thing a caller hears never waits for a model.
- **Business facts live in the system prompt**, so price and hours questions are answered in one request, without a tool round.
- **Effort defaults to `low`.** Booking a slot is not a hard reasoning task, and thinking time is silence on the line.
- **A turn with a tool costs two model round trips.** For the phone product, play a short filler ("ek second, check karta hoon") while `find_slots` runs, and stream the reply.

## Browser call vs phone line

| | Browser call (MVP) | Phone line (full product) |
|---|---|---|
| Caller needs | A link, a microphone, a modern browser | Any phone |
| Audio path | One recorded clip per turn, uploaded over HTTPS | 8 kHz telephone audio streamed both ways over a WebSocket from the telephony provider |
| Turn taking | Push to talk; pressing the button stops the voice | Voice activity detection; the caller can interrupt (barge-in), so the reply must stop mid-sentence |
| Speech-to-text | Batch, after the clip ends | Streaming, with partial results; tuned for phone-quality audio |
| Text-to-speech | Browser voices (Urdu voices often missing) | A speech service with good Urdu and English voices |
| Cost | Server only | Per-minute telephony charges plus speech services |
| Good for | Demos, a website widget, testing the agent logic | Real customers |

The agent loop, the tools and the checks are the same in both. Only the voice layer changes, which is why the MVP starts with the browser: everything that decides what is booked can be built and tested without a phone line.

### Connecting a phone line

1. Rent a number from a telephony provider (or connect a SIP trunk from a local operator) and point incoming calls at a webhook in your app.
2. The webhook answers with instructions to stream the call audio to your WebSocket endpoint.
3. For each call: create a call record, play the greeting, and run streaming speech-to-text on the incoming audio.
4. When end-of-speech is detected, run `take_turn` with the text. Stream the reply into text-to-speech and the audio back down the WebSocket.
5. If the caller starts speaking while the reply is playing, stop playback and start a new turn.
6. A human handoff transfers the call to the business's own number instead of only creating a callback.

## Double-booking protection

Two callers can ask for the last free bay at the same moment. Three layers keep that from becoming two bookings:

1. **`find_slots` reads current capacity** (bookings plus unexpired holds) every time. Nothing is cached between turns.
2. **`hold_slot` checks capacity again inside `BEGIN IMMEDIATE`**, the SQLite write lock, and inserts the hold in the same transaction. The second caller gets `"error": "full"` and the model offers another time. In PostgreSQL, use a `SERIALIZABLE` transaction or lock the business's day row (`SELECT ... FOR UPDATE`).
3. **A hold reserves the bay while it is read back.** It expires after `RECEPTION_HOLD_MINUTES` (10 by default) or when the call ends, so an abandoned call doesn't block a slot for long.

Capacity is the number of bookings running at the same moment, not the number of bookings that start at the same time. A 2-hour general service at 10:00 still takes a bay at 11:30. `max_overlap` in `app/business.py` counts the busiest moment inside a requested interval.

## Speech-to-text options

| Option | Good | Watch out |
|---|---|---|
| faster-whisper `small`, CPU (MVP) | No fee, private, handles Urdu and English | Not streaming; seconds per clip on a CPU; first run downloads the model |
| faster-whisper `large-v3`, GPU | Better Urdu, names and numbers | A GPU server to keep busy |
| Hosted streaming speech-to-text | Partial results, end-of-speech detection, phone-audio models | Per-minute price; audio leaves your servers; check Urdu quality yourself |

Whatever you choose, give it hints: the MVP passes the business name and service names as Whisper's `initial_prompt`, which helps it spell "Raftaar" and "computer scan" correctly.

## Technology choices

| Choice | Why | Alternatives |
|---|---|---|
| FastAPI | Simple, typed, async-ready for WebSockets later | Django, Node.js |
| SQLite (MVP) → PostgreSQL | One file to start; PostgreSQL for concurrent calls and row locks | MySQL |
| Messages API with a manual tool loop | Full control over every step: the reply checks, notes as system messages, keeping tool results when a later request fails | The SDK tool runner (less code, but the checks need hooks); Managed Agents (Anthropic hosts the loop, but each turn must answer in about a second, and the tools need the live booking database) |
| JSON business file | Easy to read, edit and review in a pull request | An admin UI writing to the database (full product) |
| Browser `speechSynthesis` (MVP) | Free and instant | Any text-to-speech service for the phone product |

## Scaling notes

- **Calls are short and independent.** The service is stateless apart from the database, so run several copies behind a load balancer. A live phone call keeps its WebSocket on one copy.
- **Per-call lock.** In the MVP it is in memory. With several copies, use a database advisory lock or route each call to one copy.
- **The database is the bottleneck for bookings,** not the model. Keep holds and bookings in one table per business and index by start time.
- **Rate limits.** Each turn makes one to three model requests. At peak hours, a business with many lines needs a rate limit that covers all of them, and a fallback reply when it is hit.
- **Prompt cache by business.** The tool list and system prompt are the same for every call of one business, so concurrent calls share the cached prefix.
