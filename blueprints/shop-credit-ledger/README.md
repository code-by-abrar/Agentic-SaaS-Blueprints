# AI Shop Credit Ledger

> An agent that keeps a small shop's credit ledger from the messages the shopkeeper already writes, like "Gave Ahmed 500 of groceries", and prepares polite payment reminders with the exact amount owed.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting, no backups and stores data in a local SQLite file. AI can misread a message, so the shopkeeper confirms large entries and can correct any entry. Nothing here is accounting, legal or financial advice, and the MVP should not be anyone's only record of money owed. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real customers.

| Quick Facts | |
|---|---|
| Category | Emerging markets |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1–2 weeks · Full product: 3–4 months |
| Core stack | FastAPI · PostgreSQL · Claude API · WhatsApp Business API · speech-to-text |
| Key concepts | Informal-message understanding, the model reads and code counts, append-only ledger, human confirmation for big amounts, fuzzy name matching, unit economics for low-price markets |
| Monetization | Small monthly fee per shop (Rs 300–1,000), or free with paid extras (SMS/WhatsApp reminders, multiple staff, reports) |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Millions of small shops in Pakistan, South Asia and other emerging markets sell on credit. Neighbours buy daily goods and pay at the end of the week or month.
- The record is a paper register or the shopkeeper's memory. Pages get lost, handwriting is unclear, and totals are added by hand.
- Disputes are common ("but I paid you 500!"), and asking for money is socially awkward, so reminders are late or never sent.
- Existing ledger apps want forms: pick customer, type amount, choose credit or debit. Busy shopkeepers serving a queue don't fill forms. They do send WhatsApp messages and voice notes all day.

## The solution

An agent that:

1. **Understands the shopkeeper's own words**: informal English or their own language (for example Urdu), numbers in words ("two and a half thousand"), several entries in one message, and later voice notes.
2. **Writes entries through tools**, and every balance it reports comes from the database, never from the model's arithmetic.
3. **Keeps the money rules in code**: no payment larger than what's owed, no absurd amounts, repeated messages caught, big entries confirmed by the shopkeeper.
4. **Never edits history.** Mistakes are fixed with correction entries, so the ledger can be trusted in a dispute.
5. **Prepares reminders** with the exact amount in a polite, fixed template. The shopkeeper decides when to send.

```mermaid
flowchart LR
    S[Shopkeeper<br/>text · voice note · WhatsApp] --> A[Ledger agent<br/>Claude + tools]
    A -->|find, record, correct| L[(Ledger<br/>append-only)]
    A -->|big entries| P[Pending list<br/>shopkeeper confirms]
    P --> L
    A -->|reminder draft| R[WhatsApp message<br/>shopkeeper taps send]
    R --> C[Customer]
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000> and type "Gave Hina 250 of milk on credit". Details and things to try: [`mvp/README.md`](mvp/README.md).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Who uses it, features, user stories, MVP vs full scope, market, pricing |
| 2 | [Architecture](02-architecture.md) | Channels (web, WhatsApp, voice), message flow, voice pipeline, technology choices |
| 3 | [Agents](03-agents.md) | Agent loop, tools and their risk levels, prompt, informal-message handling, human confirmation |
| 4 | [Data model](04-data-model.md) | Append-only ledger, balances, tenant isolation, retention |
| 5 | [API](05-api.md) | Chat API, WhatsApp webhook, confirmations, exports |
| 6 | [Deployment](06-deployment.md) | Low-cost VPS setup and a cloud setup, backups |
| 7 | [Cost](07-cost.md) | LLM cost per message and per shop, why unit economics drive the design |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Misread amounts, wrong customer, disputes, how to test with real messages |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| The model reads, the code counts | Language models are good at "two and a half thousand = 2500" and bad at being trusted with sums. Balances are `SUM()` in the database and the prompt forbids arithmetic ([03-agents.md](03-agents.md#what-the-model-decides-and-what-the-code-decides)) |
| Append-only ledger with reversal entries | A ledger is evidence in a dispute. If entries could be edited, nobody could trust it, including the shopkeeper ([04-data-model.md](04-data-model.md)) |
| Ask, don't guess, when a name matches two people | Writing Rs 2,000 on the wrong Ahmed's page is the most damaging mistake this product can make |
| Confirm only large entries | Confirming every entry brings back the form-filling we're trying to remove. A threshold keeps the shopkeeper in control of the risky part only |
| Reminders are drafts the shopkeeper sends | Asking for money is socially sensitive. The shop owns the relationship; the app must never message a customer on its own in the MVP |
| One agent with tools, not several | One short conversation, a handful of actions. More agents would add cost and latency for no gain ([03-agents.md](03-agents.md#why-one-agent)) |
| Design for cost from day one | A corner grocery store can pay a few hundred rupees a month. That budget decides the model, the number of calls per message and the history length ([07-cost.md](07-cost.md)) |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
