# AI Voice Receptionist

> An AI receptionist that answers calls for a small business. It checks real availability, books, moves and cancels appointments, answers questions from the price list, and passes everything else to a person as a callback. Claude does the talking. Code decides what is true: which slots are free, whether a booking may be confirmed, and which prices may be said out loud.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login and no rate limiting, stores data in a local SQLite file, and takes calls in the browser, not on a phone line. An AI that talks to customers will sometimes mishear names and numbers, so every booking is read back before it is confirmed. Tell callers they are talking to an AI, and check your country's rules on recording calls and storing phone numbers. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real users.

| Quick Facts | |
|---|---|
| Category | Popular |
| Difficulty | ⭐⭐⭐ Intermediate–Advanced |
| Solo build time | MVP: 2–3 weeks · Full product: 4–6 months |
| Core stack | FastAPI · PostgreSQL · faster-whisper (speech-to-text) · Claude API with tool use · browser or phone (SIP / telephony provider) · Next.js |
| Key concepts | Tool-use loop, code-enforced business rules, read-back before any change, reply checks before speech, prompt caching in a multi-turn loop, latency budgets |
| Monetization | Monthly plan per business location with a quota of calls, plus a per-call price above it |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Small service businesses (workshops, salons, tutors, repair shops) miss calls all day. The person who answers the phone is also the person fixing the car. A missed call is often a lost customer.
- Most calls ask the same few things: "Are you open on Friday?", "How much is an AC service?", "Can I bring my car tomorrow at 10?", "I need to cancel."
- AI voice bots exist, but they book times that are already taken, invent prices and discounts, and confirm things the caller never agreed to. One wrong booking costs more trust than ten answered calls earn.
- In Pakistan, callers switch between Urdu and English in the same sentence, and say phone numbers in every possible format.

## The solution

A receptionist that:

1. **Greets with fixed text** that says it is an AI. No model call, no wait.
2. **Hears the caller** with open-source speech-to-text (faster-whisper) running on your own server. Only text goes to the Claude API.
3. **Talks with Claude**, which decides what to say and which tool to call: `find_slots`, `hold_slot`, `confirm_booking`, `find_booking`, `cancel_booking`, `request_callback`, `end_call`.
4. **Lets code decide what is true.** Opening hours, bay capacity, notice time and the booking window are checked in code, inside a database transaction, every time.
5. **Reads back before any change.** A held slot can only be confirmed in a *later* caller turn than the one it was read back in. The same goes for cancelling. The model can't skip it, because the tool refuses.
6. **Checks every reply before it is spoken.** A price that isn't on the price list, a reply too long to listen to, or an empty reply is sent back to the model once, with a note. If it fails again, the caller hears a safe fixed line.
7. **Hands off what it can't do.** Complaints, parts prices, repairs in progress: a callback request goes to the front-desk screen.

```mermaid
flowchart LR
    C[Caller] -->|voice| STT[Speech-to-text<br/>faster-whisper, on your server]
    C -->|or typed text| A
    STT --> A[Claude<br/>tool-use loop]
    A <-->|find, hold, confirm,<br/>cancel, callback| T[Tools<br/>code enforces the rules]
    T <--> DB[(Bookings, holds,<br/>callbacks)]
    A --> K[Reply checks<br/>prices, length]
    K -->|spoken by the browser| C
    DB --> F[Front desk<br/>day sheet, callbacks]
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000>, press **Start call**, and either hold the button and talk, or type what a caller would say. The **Front desk** tab shows the day's bookings and callbacks. The first voice turn downloads the speech model (about 500 MB for `small`); typing works without it. Details: [`mvp/README.md`](mvp/README.md).

The sample business is **Raftaar Auto Care**, a made-up car workshop in Lahore with 3 service bays, a Friday prayer break and Sundays off. Point `RECEPTION_BUSINESS_FILE` at your own JSON file to answer for another business.

A five-turn booking call costs about **$0.05** on Claude Opus 5.5, **$0.03** on Sonnet 5.5 and **$0.0015** on Haiku 5.5, with prompt caching ([07-cost.md](07-cost.md)). For a busy workshop on a phone line, the model choice decides whether the product makes money.

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Users, features, user stories, what's out of scope and why, market, pricing |
| 2 | [Architecture](02-architecture.md) | Components, one call end to end, the latency budget, browser vs phone, double-booking protection |
| 3 | [Agents](03-agents.md) | The tool loop, the tools, read-back rule, reply checks, prompt caching, append-only history, prompt injection |
| 4 | [Data model](04-data-model.md) | Calls, turns, holds, bookings, callbacks; capacity queries; retention |
| 5 | [API](05-api.md) | Calls and turns, phone webhooks, the front desk, errors |
| 6 | [Deployment](06-deployment.md) | One server with Docker Compose, connecting a phone number, going live |
| 7 | [Cost](07-cost.md) | Cost per call and per month, why caching pays here, which model a business can afford |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Wrong bookings, invented prices, mishearing, privacy, how to test a voice agent |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| A tool-use loop, not one structured call | A phone call is open-ended: the caller asks a question, changes the day, gives their number in pieces. The model needs to look things up and act in the middle of a conversation ([03-agents.md](03-agents.md#why-a-tool-loop)) |
| Code owns availability, capacity and prices | Models are good at conversation and bad at calendars. Every slot comes from `find_slots`, every hold is checked again inside a database transaction, and replies with prices that aren't on the list are not spoken ([03-agents.md](03-agents.md#what-the-model-decides-vs-what-code-decides)) |
| Read back before any change, enforced by the tool | "Confirm in a later caller turn" is a rule the code can check. A prompt instruction alone can be skipped; a refused tool call can't ([03-agents.md](03-agents.md#the-read-back-rule)) |
| Reply checks before speech | Text on a screen can be corrected; speech can't be taken back. A wrong price said out loud becomes a promise ([03-agents.md](03-agents.md#reply-checks)) |
| Fixed greeting from code | It always says the caller is talking to an AI, costs nothing and plays instantly |
| Speech-to-text on your server, browser voice in the MVP | No per-minute fee and no audio sent to another company. A real phone line needs streaming speech services; [02-architecture.md](02-architecture.md#browser-call-vs-phone-line) compares them |
| Low effort and prompt caching by default | A caller waits in silence for every reply. Low effort keeps thinking short, and caching makes each turn re-read the call so far at a tenth of the price ([07-cost.md](07-cost.md)) |
| Append-only history, notes as system messages | Claude Opus 5.5 checks that earlier thinking blocks come back unchanged. Code-to-model notes ("that reply was not spoken") go in as `role: "system"` messages, a channel callers can't imitate |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
