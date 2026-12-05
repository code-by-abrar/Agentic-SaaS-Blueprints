# 8. Roadmap

> Build the honest core first: grounded drafts, checks in code, scam rules, and the freelancer in control of sending. Everything else (the extension, teams, stats) only matters if freelancers trust the first analysis they see.

## Phases

| Phase | Goal | Scope | Rough time (solo) |
|---|---|---|---|
| 0. MVP (in `mvp/`) | Prove that analyses are honest and useful | Profile with IDs, one structured call, every check, the score, proposal edits with re-checks, mark sent, reminders, follow-up drafts | 1–2 weeks |
| 1. Private beta | Daily use by 20–50 freelancers | Accounts, PostgreSQL, a profile form, triage on Haiku 5.5 with the full analysis on request, the browser extension, email reminders, plan limits, eval set v1 | 4–6 weeks |
| 2. Launch | Paid plans | Local payments, outcome stats, retention job, proposal library, calendar feed, translated interface text | 3–4 weeks |
| 3. Agencies | Small teams | Team workspaces, shared leads and assignment, team stats | 3–4 weeks |
| 4. Less typing | Posts and profiles come in by themselves | A nightly digest of saved posts (Message Batches API), forwarded job alert emails, profile import from a CV, currency conversion, per-platform rules | 4–6 weeks |

## What to cut

If you are short on time, cut from the bottom of this list, never from the top:

| Priority | Feature | Why |
|---|---|---|
| Never cut | Claims only from the profile, checked by code | The product's whole promise |
| Never cut | No automatic applying or messaging | Protects the user's account |
| Never cut | Scam rules in code | The main safety feature, and cheap |
| Never cut | Delete a job and everything about it | Posts contain other people's details |
| Keep | Score in code with reasons | Without it the score is a guess nobody can check |
| Keep | Follow-up reminders | Small to build, directly affects replies |
| Can wait | Triage / full split | Needed for margins at scale, not for a pilot |
| Can wait | Browser extension | Paste works everywhere |
| Can wait | Stats, proposal library, calendar feed | Nice once there is history |
| Can wait | Team workspaces, email intake | For a later, smaller audience |

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | 20 real posts analysed by 3 freelancers; no invented claim reaches "mark as sent"; they say the score matches their own judgement most of the time; tests pass offline |
| Checks catch the model | A test with a made-up quote, a fake ID and a wrong budget number shows each one caught |
| Scams are caught without the model | The scam sample is "avoid" even when the scripted model reply lists no red flags |
| Reminders are right | Dates checked against a calendar for weekends, month ends and a backdated send |
| Beta ready | Login, plan limits, retention job; an eval set of 30+ labelled posts passing; LLM cost per active user under $2.50 a month |
| Launch | 100 paying users; reply rate tracked by fit label; refund rate low |
| Agencies | Teams use assignment; no two members send to the same post |

## Build it yourself

A 4-week plan for one developer, about 10–15 hours a week. Each week ends with something you can show.

### Week 1: Profile and the first analysis

- Write the profile as a Pydantic model: skills, portfolio items, floors, hours, time zone, "won't take" list. Give each item an ID (`K1`, `P1`, `A1`) and render it into a prompt block.
- Store job posts in SQLite. Make one Claude call with structured output (`output_config.format` with a JSON schema) and show the raw JSON.
- Read the result for the four sample posts. Note every place the model guesses or invents.
- **Show:** paste a post, see the extracted requirements, budget and red flags.

### Week 2: Checks and the score

- Quote check (normalize case, spaces and curly quotes; support "..."), evidence ID check, budget numbers in the quote.
- Working-hours overlap with `zoneinfo`: test a night shift that crosses midnight, a client ahead of you, and the week daylight saving time changes in the US.
- Scam rules as regular expressions, with tests for real posts that must **not** match.
- The score formula and the label rules. Unit tests for each part.
- **Show:** the breakdown table, with a fake model reply where the checks visibly catch the made-up parts.

### Week 3: The proposal loop

- The proposal rules: unknown links, overstated years, placeholders, required phrases, length, price warning.
- Edit and re-check; keep the AI draft unchanged next to the edit.
- The stage machine (new, sent, replied, won, lost, skipped) with conditional updates, and "mark as sent" only without blocking flags.
- **Show:** edit a draft, add a fake link, watch "mark as sent" switch off.

### Week 4: Follow-ups and evals

- Reminder dates in code (weekends, clashes, the user's own "today"), and a short follow-up call at `low` effort.
- Build an eval set: 30 posts you label yourself (fit label, the red flags you expect, what the proposal must and must not say). Run it and record the results ([09-risks-evals.md](09-risks-evals.md)).
- Try Sonnet 5.5 and effort `low` on the eval set and compare quality and cost.
- **Show:** the eval results table, and the cost per post for each model.

### Extensions (to make it a strong final year project)

| Extension | What you learn |
|---|---|
| Triage on Haiku 5.5, full analysis on request | Multi-model design, cost per user, two prompts under one eval set |
| Browser extension (read the active tab on click) | Extension permissions, sending text safely to your API |
| Outcome tracking and reply rate by fit label | Whether the score is actually useful: measure it |
| Currency conversion for PKR, GBP, AUD budgets | Exchange rates in code, and when to refresh them |
| Proposal library with search over past wins | Embeddings or full-text search, and reusing what worked |
| A "client history" check from an official platform API | Tool use in code before the model call, rate limits |
