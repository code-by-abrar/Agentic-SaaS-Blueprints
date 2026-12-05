# 8. Roadmap

## Phases

| Phase | Time (small team) | Goal | Scope |
|---|---|---|---|
| **0. MVP** | 1–2 weeks | Prove the loop works | This repo's [`mvp/`](mvp/): plain-language entries, fuzzy names, ledger rules, confirmations, corrections, reminder drafts |
| **1. Pilot** | 4–6 weeks | 10–20 real shops in one area | WhatsApp text input, phone login, PostgreSQL, backups, daily summary, eval set from real (consented) messages |
| **2. Voice + cost** | 4–6 weeks | Usable by shopkeepers who don't type; viable unit cost | Voice notes with transcript echo, code fast path, cheaper model chosen by evals, per-shop caps |
| **3. SaaS** | 6–8 weeks | Self-serve, paid | Sign-up, staff roles, billing through a local wallet, exports, customer read-only links |
| **4. Grow** | ongoing | More value per shop | Reminders with opt-in and approved templates, aging reports, distributor accounts, stock purchase ledger |

## What to cut

When time is short, cut in this order (last = keep at all costs):

1. Customer read-only links
2. Exports beyond a simple CSV
3. Voice notes (text first; add voice in phase 2)
4. Daily summary
5. ~~Append-only ledger~~, ~~rules in code~~, ~~"ask which Ahmed"~~, ~~confirmation for big amounts~~, ~~backups~~: **never cut these**. They are what make the ledger trustworthy.

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | All tests pass; the "things to try" in the MVP README behave as described |
| Pilot start | Eval set ≥ 100 real messages with ≥ 98% correct amount + direction + customer; restore from backup tested |
| Pilot success | 2 weeks with ≥ 10 messages per shop per day, zero wrong-customer entries, shopkeepers keep using it without being asked |
| SaaS launch | LLM + messaging cost per shop below 15% of the price; a new shop onboards without help |

---

## Build it yourself

A 4-week plan for one person, for example as a final year project or a portfolio piece. Start from the MVP in this folder or from scratch.

### Week 1: Ledger first, no AI
- FastAPI + PostgreSQL (Docker Compose), migrations
- Tables: `customers`, `entries` (append-only, integer amounts, `delta`), `reminders`
- The rules as pure functions with unit tests: limits, overpayment, duplicates, confirmation, reversals
- A simple form-based page to add entries and see balances
- **Checkpoint:** you can run a shop's ledger by hand, and every rule has a passing test

### Week 2: The agent
- Tools: `find_customer` (fuzzy), `record_entry`, `get_customer_ledger`, `list_balances`
- The agent loop with a turn limit, `is_error` results and refusal handling; store history append-only
- Chat page; collect 50 test messages written the way real shopkeepers write, from friends and family (spelling variety matters)
- **Checkpoint:** "Gave Ahmed 500 of groceries" writes the entry and replies with the balance from the database

### Week 3: Safety and corrections
- Pending entries with Confirm / Reject, re-checked at confirm time
- `reverse_entry` and the correction flow
- Two-customers-same-name handling; add-customer flow
- Offline tests with a fake client (see [`mvp/tests/fakes.py`](mvp/tests/fakes.py))
- **Checkpoint:** a wrong entry can be corrected and the history still shows both

### Week 4: Reminders, evals, deploy
- Reminder drafts with a `wa.me` link and a cooldown
- Eval script over your 50+ messages: correct customer, direction, amount, and "asked when unclear" ([09-risks-evals.md](09-risks-evals.md))
- Measure tokens per message and compute cost per shop ([07-cost.md](07-cost.md))
- Deploy on a VPS behind HTTPS with login ([06-deployment.md](06-deployment.md))
- **Checkpoint:** demo video, eval score and cost per shop in your README

### Extensions (to make it a strong final year project)
1. **Voice notes:** speech-to-text, transcript echo, and an eval of number accuracy on recorded notes
2. **WhatsApp channel** through a provider's sandbox, with idempotent webhooks
3. **Code fast path** for simple messages, and a measurement of how many messages it handles and how much it saves
4. **Model comparison:** the same eval set on Opus 5.5, Sonnet 5.5 and Haiku 5.5, with accuracy and cost per message
5. **Customer view:** a read-only link per customer and a "This entry is wrong" dispute button
6. **Other languages and scripts:** for example an Urdu right-to-left UI and replies in that script
7. **Multi-tenant** with row-level security and a test that proves one shop can't see another's customers

Each extension is a self-contained chapter for a project report: problem, design, implementation, evaluation.
