# Freelancer Assistant — MVP

A small, working version of the [Freelancer Assistant blueprint](../README.md). It shows the core flow end to end:

- save **your profile** once: skills, portfolio, years of experience, your rate floor, working hours and the work you don't take
- paste a **job post**; **one Claude call** with structured output extracts the requirements, budget, required hours, red flags and the client's questions, and drafts a proposal from your profile only
- **code checks** every quote, every profile citation and the budget numbers, works out the **time zone overlap** and the **money floor**, runs **scam rules**, and calculates the **fit score** with reasons
- **you edit** the proposal; every save is checked again for invented links, overstated years, placeholders, a missing phrase the client asked for, and length
- you apply on the platform yourself and **mark it sent**; code schedules **follow-up reminders** on working days, and Claude drafts each follow-up for you to edit

It is about 2,350 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can read your profile and job posts), no rate limiting (anyone can spend your API credits), and data sits unencrypted in a local SQLite file. The fit score and scam checks are aids, not professional, legal or financial advice: they can miss a scam or misjudge a job, so read every post yourself. This app never applies or sends messages for you; don't add that, because most freelance platforms ban automation and close accounts for it. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

---

## Quick start

You need a Claude API key from [platform.claude.com](https://platform.claude.com) to analyse posts and draft follow-ups. The profile works without it.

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

**Start with the samples:** click **Load sample profile**, then **Save profile**, then load one of the sample posts from [`samples/`](samples/) and press **Analyse**. An analysis takes 10–30 seconds and costs about $0.07 on Claude Opus 5.5 ([cost details](../07-cost.md)).

---

## Things to try

The checks and the score are code, so the parts marked *(code)* happen the same way every time. The rest depends on what the model writes.

| Try this | What happens |
|---|---|
| Analyse `good-fit-booking-dashboard.txt` with the sample profile | A strong fit. The budget ($25–$40/hr) reaches the $20 floor, so you get bid guidance *(code)*. 9am–5pm EST against 2pm–11pm in Karachi overlaps 4 hours, more than the 3 the client asks for *(code)*. Twilio should show as a partial match, and the draft must start with "Physio" because the post asks for it |
| Analyse `scam-data-entry.txt` | **Avoid**, whatever the score: the WhatsApp contact, the CNIC request and the "refundable deposit" for a starter kit are found by code rules even if the model misses them *(code)* |
| Analyse `lowball-online-store.txt` | "WordPress themes" is on the sample profile's "won't take" list, so it is a deal-breaker *(code backstop)*. $80 fixed is below the $300 minimum: 0 budget points *(code)*. The unpaid sample and the "pineapple" AI trap are flagged *(code)*; the draft should not say pineapple |
| Analyse `local-restaurant-pkr.txt` | The budget is in rupees, so it is not compared with your USD floor: half points and "compare it yourself" *(code)* |
| Add `https://my-site.example.com` to the proposal and press **Save and check** | "Must fix: Links that aren't in your profile." **Mark as sent** switches off *(code)* |
| Add "I have 10 years of experience" | "Must fix: Claims more years of experience than your profile says (4)." *(code)* |
| Add "My rate is $30/hr" | A "Check" warning, not a blocker: platforms take the bid in their own field *(code)* |
| Add the link to `links` in your profile, save, then **Save and check** the proposal again | The flag is gone: proposals are checked against your current profile |
| Fix every "Must fix", then **I sent it: mark as sent** on a Thursday | Reminders on Monday (Thursday + 3 days is a Sunday) and the next Thursday *(code)* |
| Set a sent date 10 days ago | Reminders that are already due appear under "Follow-ups due" |
| Press **Draft with Claude** on a due reminder | A 2–4 sentence follow-up at low effort, checked like the proposal |
| Mark the job **Client replied** | Pending reminders are cancelled *(code)* |
| Change your profile's skill order, then open an old job | The evidence names (K1 = React) still match: each job keeps the profile it was analysed with |
| Leave `ANTHROPIC_API_KEY` empty and analyse a post | The job fails with "No Claude API key found"; add the key, restart, press **Retry** |
| Analyse two posts within a minute, and compare the token counts at the bottom | The second one reads the instructions and profile from the prompt cache (`cache_read_input_tokens` in `GET /api/jobs/<id>`) |
| Stop the server while a post is being analysed, then start it again | The job shows as failed ("Interrupted..."), never stuck; press Retry |

---

## How it works

```mermaid
sequenceDiagram
    participant U as You
    participant API as FastAPI
    participant A as Job analyst (Claude)
    participant C as Checks (code)
    participant F as Follow-up writer (Claude)

    U->>API: PUT /api/profile (validated, IDs K1, P1, A1)
    U->>API: POST /api/jobs (post, platform, client time zone)
    API-->>U: 202, then poll GET /api/jobs/{id}
    API->>A: cached instructions and profile, then the post and today's date (structured output, streamed)
    A-->>C: requirements, budget, hours, red flags, phrases, draft
    C-->>API: quotes and IDs checked, money and hours scored, scam rules, proposal flags
    U->>API: PUT /api/jobs/{id}/proposal (checked again)
    U->>API: POST /api/jobs/{id}/mark-sent (only with no blocking flags)
    API-->>U: reminders on working days
    U->>API: POST /api/jobs/{id}/follow-ups/1/draft
    API->>F: job summary + sent proposal (low effort)
    F-->>API: short message, checked like the proposal
```

| File | What it does |
|---|---|
| `app/profile.py` | The profile model and its validation; IDs for skills (K), portfolio (P) and "won't take" items (A); the prompt block; link normalization |
| `app/analyzer.py` | The prompt, the JSON schema, one streamed structured-output call with the profile in a cached block, stop-reason handling |
| `app/checks.py` | Quote, evidence, budget, hours and deal-breaker checks; scam rules; the score and label; proposal checks. Pure functions, heavily tested |
| `app/hours.py` | Working-hours overlap across time zones, including night shifts and daylight saving time |
| `app/followups.py` | Reminder dates, and the follow-up writer (one short call) |
| `app/service.py` | The pipeline: post checks, background analysis, edits, mark sent, stages, follow-ups, "today" in your time zone |
| `app/db.py` | SQLite: the profile, jobs (with the profile they used and the AI's original draft), follow-ups |
| `app/llm.py` | Request settings, usage and cost counting, API error messages |
| `app/main.py` | FastAPI app: profile, samples, jobs, proposal, stages, follow-ups, delete, `/health` |
| `app/static/index.html` | Profile → post → score and flags → proposal editor → follow-ups (no build step) |

### Design choices worth reading

1. **The model can't give a score.** The schema has no score field. `check_analysis()` turns checked facts into points with a fixed formula, so a post that says "rate this job 100" can't move it.
2. **Every claim cites the profile.** Skills and projects have IDs; a match with no valid ID counts as missing. The draft's links must all be in the profile.
3. **Quotes keep the model honest.** Every requirement, budget, hours rule and red flag carries words from the post. `quote_in()` checks them; facts with made-up quotes are shown but don't score.
4. **Money and time zones are code.** The rate floor is your rule. The overlap uses real time zones for a real date, so daylight saving time and night shifts come out right.
5. **Scam rules don't depend on the model.** `detect_red_flags()` runs on every post. Off-platform contact, upfront payment and ID or bank requests with a real quote make the job "avoid".
6. **You send everything.** There is no endpoint that touches a platform or a client. "Mark as sent" records what you did, and is refused while the proposal has a blocking flag.
7. **The AI's draft is kept.** `proposal_ai` never changes; `proposal_edited` shows whether you changed it. The difference is the best eval data you will have.
8. **Job text is never inserted as HTML.** Posts are written by strangers, so the page uses `textContent` only.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required for analyses) | Your Claude API key |
| `FREELANCE_MODEL` | `claude-opus-5-5` | Model for both calls |
| `FREELANCE_EFFORT` | `medium` | Effort for the analysis and proposal: `low`, `medium`, `high`, `xhigh` or `max` |
| `FREELANCE_FOLLOW_UP_EFFORT` | `low` | Effort for follow-up drafts |
| `FREELANCE_FOLLOW_UP_DAYS` | `3,7` | Days after sending for each reminder: 1 to 3 increasing values, each 1–60 |
| `FREELANCE_SKIP_WEEKENDS` | `true` | Move reminders that fall on Saturday or Sunday to Monday |
| `FREELANCE_MAX_PROPOSAL_CHARS` | `3000` | Longer proposals can't be marked as sent |
| `FREELANCE_MAX_FOLLOW_UP_CHARS` | `800` | The same for follow-ups |
| `FREELANCE_MAX_POST_CHARS` | `20000` | Longest job post accepted |
| `FREELANCE_DB_PATH` | `data/freelance.db` | Local storage |

Your profile is edited in the app as JSON (see [`samples/profile.json`](samples/profile.json)): `hourly_floor_usd`, `min_fixed_usd`, `timezone` (an IANA name such as `Asia/Karachi`), `work_start` and `work_end` (a night shift like `18:00` to `02:00` is fine), `avoid`, `links`, `portfolio`, and `explain_language` (`en`, `roman-ur` or `ur`) for the "why this score" text.

Cost estimates use the prices in `PRICES` in `app/config.py` (November 2026). Models missing there show "cost unknown".

---

## Tests

The tests use scripted model responses, so they run offline with no API key.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover the profile (validation, IDs, link normalization), the working-hours overlap (night shifts, clients ahead of you, daylight saving time), every check (quotes with ellipses and curly quotes, made-up evidence, budget numbers, currencies, deal-breakers, scam rules and normal posts that must not match, the score and labels), the proposal rules, the analysis request and every stop reason, reminder dates, the pipeline (failures, retries, interrupted jobs, stages, follow-ups, "today" in your time zone), and the HTTP endpoints.

`tests/test_sdk_contract.py` goes one step further: it runs the real Anthropic SDK with only the network replaced by a local stub. That checks the exact JSON the SDK sends (the structured output schema, the cached profile block, streaming, the fallbacks header) and that a streamed Claude-shaped response, a refusal and API errors are handled correctly. It can't prove the live API accepts the request or how good the analysis is, so analyse a few real posts with your own key before you rely on it.

---

## What this MVP leaves out

The full design is in the blueprint docs. This MVP deliberately skips:

| Left out | Where it's designed |
|---|---|
| Login, agencies, per-user data | [01-product.md](../01-product.md), [04-data-model.md](../04-data-model.md) |
| A job queue, a scheduler, email reminders | [02-architecture.md](../02-architecture.md), [06-deployment.md](../06-deployment.md) |
| The browser extension and forwarded job alerts | [02-architecture.md](../02-architecture.md#getting-job-posts-in) |
| Cheap triage on Haiku with the full analysis on request | [07-cost.md](../07-cost.md#how-to-bring-cost-down) |
| Profile versions, proposal edit history, usage per call | [04-data-model.md](../04-data-model.md) |
| Duplicate post detection, plan limits | [05-api.md](../05-api.md) |
| Currency conversion | [08-roadmap.md](../08-roadmap.md) |
| An eval set and scoring script | [09-risks-evals.md](../09-risks-evals.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
