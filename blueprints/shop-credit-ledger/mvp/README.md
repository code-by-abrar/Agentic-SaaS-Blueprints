# Shop Credit Ledger — MVP

A small, working version of the [Shop Credit Ledger blueprint](../README.md). It shows the core loop end to end:

- the shopkeeper types the way they talk (**"Gave Ahmed 500 of groceries"**) and it becomes a **ledger entry** with the new balance
- it asks **"kaun sa Ahmed?"** when two customers share a name, and never guesses
- **money rules live in code**: overpayments are refused, repeated messages are caught, big entries wait for the shopkeeper's **Confirm**
- mistakes are fixed with a **correction entry**; nothing is ever edited or deleted
- it prepares a polite **WhatsApp reminder** with the exact balance, which the shopkeeper sends with one tap

It is about 1,300 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can read and change the ledger), no rate limiting (anyone can spend your API credits), and data sits unencrypted in a local SQLite file with no backups. Don't expose it to the internet and don't use it as your only record of real money. It is not accounting or legal advice. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

---

## Quick start

You need a Claude API key from [platform.claude.com](https://platform.claude.com).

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

---

## Things to try

The sample shop has five customers (see `data/seed_ledger.json`; the phone numbers use the unassigned `0399` prefix, so they are fake):

| Customer | Balance |
|---|---|
| Ahmed Raza (street 3) | Rs 1,150 |
| Ahmed (milkman) | Rs 800 |
| Sana Malik | Rs 0 |
| Bilal Khan | Rs 5,000 (no payment yet) |
| Hina Tariq | Rs 300 (no phone number) |

| Try this | What happens |
|---|---|
| "Gave Hina 250 of milk on credit" | Credit of Rs 250 saved; new balance Rs 550 |
| "Ahmed paid back 300" | Two Ahmeds: it asks which one. Answer "the milkman" and the payment is saved |
| "Hina paid 1000" | Refused: more than her balance (advance payments aren't supported) |
| Send "Gave Hina 250 of milk on credit" a second time | Caught as a possible duplicate; it asks before saving again |
| "Gave Sana 15000 of groceries on credit" | Above the Rs 10,000 limit, so it waits in the **Pending** tab until you Confirm |
| "Who still owes money?" | Everyone who owes, biggest first, and the total |
| "Remind Bilal" | Reminder with the exact Rs 5,000 and an **Open in WhatsApp** button. Ask again: blocked for 3 days |
| "Hina's last entry was wrong, it was 205 not 250" | Reverses the wrong entry with a correction, then records Rs 205 |
| "Gave Zainab 120 of sugar" | No such customer: it asks whether to add her first |
| "Ahmed Raza two hundred and fifty, Hina one twenty-five" | Two entries from one message: Rs 250 and Rs 125 |

Open the **Ledger** tab to see balances and each customer's entries, and the **Pending** tab to confirm or reject big entries.

---

## How it works

```mermaid
sequenceDiagram
    participant S as Shopkeeper
    participant API as FastAPI
    participant A as Agent loop
    participant M as Claude
    participant T as Tools + ledger rules

    S->>API: POST /api/chat "Gave Ahmed 500 of groceries"
    API->>A: reply(conversation, message)
    loop until Claude stops asking for tools (max 8 turns)
        A->>M: history + tools
        M-->>A: tool_use (find_customer, record_entry, ...)
        A->>T: run tool (rules checked in code)
        T-->>A: result with the new balance from the database
    end
    M-->>A: short reply in the shopkeeper's language
    A->>API: reply, entry IDs, pending IDs, reminders
    API-->>S: JSON
    S->>API: POST /api/entries/{id}/confirm (big entries only)
```

| File | What it does |
|---|---|
| `app/agent.py` | The agent loop: call Claude, run tools, repeat, then build the reply |
| `app/tools.py` | Tool definitions (strict JSON schemas) and the code that runs them |
| `app/ledger.py` | The ledger rules as pure functions: limits, duplicates, corrections, reminders, fuzzy name matching |
| `app/db.py` | SQLite: customers, entries (append-only), reminders, conversations, messages |
| `app/main.py` | FastAPI app: `/api/chat`, `/api/customers`, `/api/pending`, confirm/reject, `/health`, the page |
| `app/static/index.html` | Chat, ledger and pending views (no build step) |

### Design choices worth reading

1. **The model reads, the code counts.** Claude turns "two and a half thousand" into `2500` and picks the customer. Every balance in a reply comes from `SUM(delta)` in the database, and the prompt forbids doing arithmetic.
2. **Rules in code, not in the prompt.** `check_new_entry()` in `ledger.py` refuses overpayments and absurd amounts, catches repeated messages, and sends big entries for confirmation. No wording in a message can change that.
3. **Append-only ledger.** An entry's amount, type and customer never change. A mistake gets a `reversal` entry that points at the original, so the ledger always shows what happened and when. This is how paper ledgers earn trust too: you cross out and write again, you don't tear the page.
4. **Never guess the customer.** `find_customer` returns every fuzzy match (Ahmad = Ahmed). Two matches means a question, not a coin toss.
5. **Duplicate check instead of exactly-once delivery.** If the network drops after an entry is saved, the shopkeeper resends. The same customer, type and amount within 10 minutes is flagged, and only saved again after they say it's really a second entry.
6. **Re-check at confirm time.** A pending payment is checked against the balance again when it's confirmed, because other entries may have changed it.
7. **Reminders are drafts.** The text is a fixed, polite template with the amount from the database. The app never messages a customer on its own; the shopkeeper taps send in WhatsApp. One reminder per customer per 3 days.
8. **Original message kept.** Each entry stores the message it came from (`source_text`), so a disputed entry can be traced back to what the shopkeeper actually wrote.
9. **Server-side fallbacks.** On models that support it, `fallbacks="default"` lets the API retry a declined request on a suitable fallback model within the same call.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required) | Your Claude API key |
| `LEDGER_MODEL` | `claude-opus-5-5` | Claude model. Fallbacks are only sent to models that support them |
| `LEDGER_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `LEDGER_MAX_TURNS` | `8` | Max Claude calls per message |
| `LEDGER_SHOP_NAME` | `Corner General Store` | Used in the prompt and in reminders |
| `LEDGER_CONFIRM_ABOVE` | `10000` | Entries above this (in rupees) wait for Confirm |
| `LEDGER_MAX_ENTRY` | `500000` | Larger entries are refused as likely typos |
| `LEDGER_DUPLICATE_WINDOW_MINUTES` | `10` | Window for the repeated-message check |
| `LEDGER_REMINDER_COOLDOWN_DAYS` | `3` | Minimum days between reminders to one customer |
| `LEDGER_UTC_OFFSET_HOURS` | `5` | Shop's time zone for dates shown to Claude (Pakistan: 5) |
| `LEDGER_DB_PATH` | `data/ledger.db` | SQLite file |

---

## Tests

The tests use scripted fake responses, so they run offline with no API key and cost nothing.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover every ledger rule, fuzzy name matching, each tool against a real temporary database, the agent loop (parallel tool calls, refusals, the turn limit, append-only history), the confirm/reject flow and the HTTP endpoints.

`tests/test_sdk_contract.py` runs the real Anthropic SDK with only the network replaced by a local stub, to check the exact request body and headers and that Claude-shaped responses parse correctly. It can't prove the live API accepts the request, so try a few real messages with your own key before you rely on it.

---

## What this MVP leaves out

| Left out | Where it's designed |
|---|---|
| Voice notes (speech-to-text) | [02-architecture.md](../02-architecture.md#voice-notes) |
| WhatsApp as the input channel (the shopkeeper messages a business number) | [02-architecture.md](../02-architecture.md) |
| Sending reminders automatically, with customer opt-in | [03-agents.md](../03-agents.md) |
| Login, many shops (multi-tenant), backups, export to PDF/Excel | [04-data-model.md](../04-data-model.md), [06-deployment.md](../06-deployment.md) |
| Customer-side view ("my account" link for the customer) | [01-product.md](../01-product.md) |
| Evals with real shopkeeper messages | [09-risks-evals.md](../09-risks-evals.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
