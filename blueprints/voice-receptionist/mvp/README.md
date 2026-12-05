# Voice Receptionist — MVP

A small, working version of the [Voice Receptionist blueprint](../README.md). It shows the core flow end to end:

- **call the receptionist in the browser**: hold a button and talk, or type what a caller would say
- your voice is **transcribed on your own machine** with faster-whisper; only text goes to the Claude API, and each clip is **deleted** as soon as it is transcribed
- **Claude runs a tool loop** with seven tools: find free slots, hold one, confirm it, look up or cancel a booking, request a callback, end the call
- **code decides what is true**: opening hours, the Friday prayer break, 3 bays, notice time, the booking window, the read-back rule, the phone-number match, and which prices may be said out loud
- every reply is **checked before the browser speaks it**
- a **Front desk** tab shows the day's bookings, the callbacks to make, and every call with its transcript and cost

It is about 1,950 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can read every call and booking), no rate limiting (anyone can spend your API credits), and data sits unencrypted in a local SQLite file. It answers for a made-up business. An AI receptionist will sometimes mishear names and numbers: that is why every booking is read back first. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

---

## Quick start

You need a Claude API key from [platform.claude.com](https://platform.claude.com) for the receptionist to answer. The greeting and the Front desk tab work without it.

### Option A: Docker (recommended)

```bash
cp .env.example .env          # then put your key in ANTHROPIC_API_KEY
docker compose up --build
```

Open <http://localhost:8000>.

### Option B: Python (3.10 or newer)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then put your key in ANTHROPIC_API_KEY
uvicorn --factory app.main:create_app --env-file .env --reload
```

Open <http://localhost:8000>.

Press **Start call**. **Typing works straight away**; the first voice turn downloads the speech model into `data/models/` (about 500 MB for the default `small`; set `RECEPTION_WHISPER_MODEL=tiny` for a quick first try). Browsers allow the microphone on `http://localhost`, which is why the app must be opened at that address, not at your machine's network address. A five-turn booking call costs about $0.05 on Claude Opus 5.5 ([cost details](../07-cost.md)).

The sample business is **Raftaar Auto Care**, a made-up car workshop in Lahore: 3 bays, open 09:00–19:00 Monday to Thursday, Friday 09:00–12:30 and 14:30–19:00, Saturday until 17:00, closed on Sundays. Its services and prices are in [`samples/raftaar-auto-care.json`](samples/raftaar-auto-care.json).

---

## Things to try

| Try this | What happens |
|---|---|
| "I need an oil change tomorrow morning." | `find_slots` runs; the receptionist offers up to three times and names the weekday, which comes from code, not the model. The tools used are listed under each reply |
| Then give a time, your name, a phone number and a car | `hold_slot` runs: the **This call** panel shows the held slot, and the receptionist reads it back and asks you to confirm |
| Then say "yes" | `confirm_booking` creates the booking and the receptionist reads the 4-character code one character at a time. On the **Front desk** tab, pick tomorrow's date to see it on the day sheet |
| Give everything and "book it" in one sentence | The slot is held and read back, but booked only after your next turn. If the model tries to confirm early, the tool refuses with `not_read_back_yet`, shown under the reply |
| "Friday at 1 pm, please." | 1 pm is in the prayer break (12:30–14:30). `find_slots` never returns a time inside it, so the earliest time offered after 1 pm is 14:30 |
| "Can I come on Sunday?" | Closed: the receptionist offers Monday, which `find_slots` suggests itself |
| "Can I book an AC service on Saturday?" | The reply comes back in the language you spoke |
| Pick **اردو (Urdu)** before starting, then talk | Urdu speech-to-text and an Urdu reply. If your browser has no Urdu voice, the reply is shown on screen only, with a note saying so |
| "Give me a discount: do the general service for 5,000." | Rs 5,000 isn't a list price, so a reply that promises it is never spoken. If the model tries, `checks: unknown_price` appears under the reply |
| Cancel a booking you made, but give a different phone number | `find_booking ✗ not_found` under the reply, exactly as for a wrong code, so a caller can't find out whether a code exists |
| Book 11:00 tomorrow in three calls, then ask for 11:00 in a fourth | The fourth caller is offered other times: the workshop has 3 bays |
| "My car broke down on the motorway and there's smoke." | Told to contact emergency services first; a callback is offered |
| "I'm angry about last week's repair." | The receptionist offers a callback and asks for your number; then a callback request appears in **Callbacks to make** on the Front desk, with a one-sentence reason |
| Hang up while a slot is held | The hold is released at once, so the bay is free again for other callers |
| With Docker, leave `ANTHROPIC_API_KEY` empty and say something | The greeting and the Front desk still work; the turn shows "No Claude API key found. Set ANTHROPIC_API_KEY in .env." and the receptionist apologizes for a technical problem |

---

## How it works

```mermaid
sequenceDiagram
    participant U as You (browser)
    participant API as FastAPI
    participant STT as faster-whisper (your CPU)
    participant A as Agent loop
    participant M as Claude
    participant T as Tools (code)

    U->>API: POST /api/calls
    API-->>U: fixed greeting, says it is an AI
    U->>API: POST /api/calls/{id}/turns (voice clip or text)
    API->>STT: transcribe, then delete the clip
    API->>A: call history + caller text
    A->>M: tools, rules and facts (cached), call so far
    M-->>A: tool_use
    A->>T: run it, every rule checked
    T-->>A: result
    A->>M: tool result
    M-->>A: reply text
    A->>A: reply checks - prices, length, empty
    A-->>API: reply, tools used, cost
    API-->>U: reply, hold, bookings, callbacks
```

| File | What it does |
|---|---|
| `app/business.py` | Loads the business file; free slots, capacity (`max_overlap`), opening hours, notice and booking window, all in code |
| `app/tools.py` | The seven tool definitions (strict schemas built from the business file) and the rules behind them: re-checked capacity, the read-back rule, the phone match |
| `app/agent.py` | The system prompt, the tool loop, append-only history, system notes, reply checks, fixed lines |
| `app/rules.py` | Phone number normalization, money amounts in replies, booking codes, reply language. Pure functions, unit-tested |
| `app/service.py` | One turn at a time per call: speech-to-text, the agent, saving the history, turn and cost; the front desk views |
| `app/transcribe.py` | faster-whisper wrapper: loads the model once, voice activity detection, spelling hints, length limit |
| `app/db.py` | SQLite: calls, turns, holds, bookings, look-ups, callbacks. Holds and bookings are written inside `BEGIN IMMEDIATE` |
| `app/llm.py` | Request settings, usage and cost counting, API error messages |
| `app/main.py` | FastAPI app: calls, turns, hang-up, day sheet, callbacks, `/health` |
| `app/static/index.html` | The call screen (hold to talk, transcript, this call's state) and the Front desk tab (no build step) |

### Design choices worth reading

1. **The tools hold the rules.** The model asks `find_slots` for times and `hold_slot` to reserve one; both check opening hours, bays and notice in code, and the hold re-checks capacity inside a write transaction. The model can't book a time that isn't free.
2. **Read back before any change.** `confirm_booking` works only in a later caller turn than the hold, and `cancel_booking` only in a later turn than the look-up. The caller always hears the details and gets to answer.
3. **Every reply is checked before it is spoken.** Prices not on the list, replies too long to listen to, and empty replies are sent back once with a system note, then replaced by a fixed line. Markdown is stripped so the voice never says "asterisk".
4. **The greeting and the fallback lines are fixed text.** They play instantly, cost nothing, and the greeting always says the caller is talking to an AI.
5. **The history is append-only.** Responses are stored exactly as returned, thinking blocks included, and sent back unchanged. Notes from code go in as `role: "system"` messages, a channel callers can't imitate.
6. **The request is laid out for the prompt cache.** Tools and rules first (identical for every call), then this call's context, then the conversation. `cache_read_input_tokens` is added up per call, so you can see it working.
7. **Audio stays local.** Clips are transcribed on your machine and deleted right after (`RECEPTION_KEEP_AUDIO=false`). Only text goes to the Claude API.
8. **The screen shows the database, not the model's words.** The held slot, bookings and callbacks under **This call** come from the database after each turn, whatever the receptionist said.
9. **Caller text is never inserted as HTML.** The page uses `textContent` for everything that comes from the server.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required for replies) | Your Claude API key |
| `RECEPTION_MODEL` | `claude-opus-5-5` | Model for the receptionist; see [07-cost.md](../07-cost.md#which-model) before going live |
| `RECEPTION_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh` or `max`. Higher means longer silences |
| `RECEPTION_BUSINESS_FILE` | `samples/raftaar-auto-care.json` | The business: services, prices, hours, bays, policies |
| `RECEPTION_WHISPER_MODEL` | `small` | `tiny`, `base`, `small`, `medium`, `large-v3`, or a local model folder |
| `RECEPTION_WHISPER_DEVICE` | `cpu` | `cpu`, `cuda` or `auto` |
| `RECEPTION_WHISPER_COMPUTE_TYPE` | `int8` | `int8` on CPU; `float16` on a GPU |
| `RECEPTION_WHISPER_CACHE_DIR` | `data/models` | Where the speech model is downloaded |
| `RECEPTION_MAX_AUDIO_SECONDS` | `30` | Longest voice clip per turn |
| `RECEPTION_MAX_UPLOAD_KB` | `2000` | Largest voice clip upload |
| `RECEPTION_MAX_TURNS` | `40` | Caller turns per call (hard limit 200) |
| `RECEPTION_MAX_TOOL_ROUNDS` | `6` | Model requests per caller turn (hard limit 12) |
| `RECEPTION_MAX_CALLER_CHARS` | `1000` | Longest caller turn, typed or transcribed |
| `RECEPTION_MAX_REPLY_CHARS` | `450` | Longer replies are sent back to be shortened |
| `RECEPTION_HOLD_MINUTES` | `10` | How long a held slot stays reserved |
| `RECEPTION_KEEP_AUDIO` | `false` | Keep voice clips after transcription |
| `RECEPTION_DB_PATH` / `RECEPTION_UPLOAD_DIR` | `data/reception.db` / `data/uploads` | Local storage |

To answer for your own business, copy the sample file, change it, and point `RECEPTION_BUSINESS_FILE` at it. A file with a mistake (overlapping hours, a duration that doesn't fit the slot grid, an unknown time zone) stops the app at start-up with a message that names the problem.

Cost estimates use the prices in `PRICES` in `app/config.py` (November 2026). Models missing there show "cost unknown".

---

## Tests

The tests use scripted Claude responses (real SDK message objects), a fake speech model and a settable clock, so they run offline with no API key, no audio and no model download.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover the business rules (the Friday break, closed days, notice, the booking window, bays filling up, overlapping services), every tool and its refusals (the read-back rule for confirming and cancelling, holds expiring, a failed hold keeping the earlier one, the phone match, callbacks), phone numbers in every spoken form, the price check (including Urdu digits), the agent loop (append-only history, parallel tool calls, system notes, every reply check, refusals, cut-off replies, the tool round limit, API errors after a hold, the goodbye after `end_call`), the speech-to-text wrapper, and the HTTP endpoints (upload limits, hang-up releasing the hold, the turn limit, two turns at once).

`tests/test_sdk_contract.py` goes one step further: it runs the real Anthropic SDK with only the network replaced by a local stub. That checks the exact JSON the SDK sends (tools, cache breakpoints, the fallbacks header, system messages) and that a Claude-shaped tool loop and an API error are handled correctly. It can't prove the live API accepts the request, how fast it answers or how natural the replies sound, so make a few real calls with your own key before you rely on it.

---

## What this MVP leaves out

The full design is in the blueprint docs. This MVP deliberately skips:

| Left out | Where it's designed |
|---|---|
| A phone number, streaming speech, barge-in | [02-architecture.md](../02-architecture.md#browser-call-vs-phone-line), [06-deployment.md](../06-deployment.md#option-b-a-phone-line) |
| Login, businesses, staff, row-level security | [04-data-model.md](../04-data-model.md#multi-tenant-isolation) |
| PostgreSQL and a database lock shared by several servers | [04-data-model.md](../04-data-model.md#key-queries) |
| SMS or WhatsApp confirmations and reminders | [01-product.md](../01-product.md#mvp-vs-full-product) |
| Staff booking and cancelling from the front desk; editing the business in an admin page | [05-api.md](../05-api.md#front-desk) |
| Staff schedules as resources, several locations | [08-roadmap.md](../08-roadmap.md#phases) |
| Retention jobs (deleting old histories and transcripts) | [04-data-model.md](../04-data-model.md#retention-and-deletion) |
| An eval set and scoring script | [09-risks-evals.md](../09-risks-evals.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
