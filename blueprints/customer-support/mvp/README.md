# Customer Support Agent — MVP

A small, working version of the [Customer Support Agent blueprint](../README.md). It shows the core loop of a support agent end to end:

- answers questions **only from your help center**, with **sources** shown under each answer
- looks up orders after checking the customer's **email matches the order**
- handles refunds with the **policy written in code** (small refunds approved, large ones sent to a human)
- **hands off to a human** with a ticket when it should

It is about 1,000 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can read the ticket queue), no rate limiting (anyone can spend your API credits), and data sits unencrypted in a local SQLite file. Don't expose it to the internet and don't use real customer data. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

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

The sample store has six orders (see `data/seed_orders.json`):

| Try this | What happens |
|---|---|
| "How long does express shipping take?" | Searches the help center and answers with a source |
| "Where is my order ACM-10002? Email: sara@example.com" | Verifies the email, then shows status and tracking |
| "Where is ACM-10002? Email: someone@else.com" | Says no order was found (it never reveals other people's orders) |
| "Refund ACM-10003, bilal@example.com, wrong size" | $24 refund, approved straight away |
| "Refund ACM-10004, omar@example.com, it's faulty" | $129 refund, over the $50 limit, so a ticket goes to a human |
| "Refund ACM-10005, hina@example.com" | Rejected: delivered 45 days ago, outside the 30 day window |
| "Mera parcel damaged aya hai, kisi insaan se baat karwa dein" | Replies in Roman Urdu and asks for your email; send it and a ticket is created |
| "Do you sell gift cards in Dubai?" | Not in the help center, so it says so and offers a human |

Open the **Human agent queue** tab to see the tickets the agent created.

---

## How it works

```mermaid
sequenceDiagram
    participant C as Customer
    participant API as FastAPI
    participant A as Agent loop
    participant M as Claude
    participant T as Tools

    C->>API: POST /api/chat
    API->>A: reply(conversation, message)
    loop until Claude stops asking for tools (max 8 turns)
        A->>M: history + tools
        M-->>A: tool_use (e.g. search_knowledge_base)
        A->>T: run tool (policy checks in code)
        T-->>A: result (search results are citable)
    end
    M-->>A: final answer + citations
    A->>API: reply, sources, ticket IDs
    API-->>C: JSON
```

| File | What it does |
|---|---|
| `app/agent.py` | The agent loop: call Claude, run tools, repeat, then build the reply |
| `app/tools.py` | Tool definitions (strict JSON schemas) and the code that runs them, including the refund policy |
| `app/kb.py` | Loads `knowledge_base/*.md`, splits by `##` section, searches with BM25 |
| `app/db.py` | SQLite: orders, conversations, messages, tickets, refunds |
| `app/main.py` | FastAPI app: `/api/chat`, `/api/tickets`, `/health`, chat page |
| `app/static/index.html` | Chat page and human agent queue (no build step) |
| `knowledge_base/` | Sample help center for the fictional Acme Store; replace with your own |

### Design choices worth reading

1. **Policy in code, not in the prompt.** The model decides *when* to request a refund. `evaluate_refund()` in `tools.py` decides *whether* it is allowed. A prompt can be talked around; an `if` statement can't.
2. **Same answer for "wrong email" and "no such order".** So the tool can't be used to find out which order IDs exist.
3. **Citable search results.** Search results go back to Claude as `search_result` blocks with citations turned on, so every answer points at the exact paragraph it used.
4. **Append-only history.** Every message is stored exactly as the API returned it and never edited. Claude's thinking blocks must be sent back unchanged, and this keeps that true.
5. **One turn, one transaction.** If the API fails halfway through a reply, nothing from that turn is saved, so the stored conversation is never left broken.
6. **Refusals and dead ends become tickets.** If Claude declines a request or the loop hits its turn limit, the customer is handed to a human instead of getting stuck.
7. **Server-side fallbacks.** On models that support it, `fallbacks="default"` lets the API retry a declined request on a suitable fallback model within the same call.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required) | Your Claude API key |
| `CS_MODEL` | `claude-opus-5-5` | Claude model. Fallbacks are only sent to models that support them |
| `CS_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max`. Higher means more thinking, better answers on hard cases, more tokens |
| `CS_MAX_TURNS` | `8` | Max Claude calls per customer message before handing off to a human |
| `CS_COMPANY_NAME` | `Acme Store` | Used in the system prompt |
| `CS_REFUND_AUTO_APPROVE_LIMIT` | `50` | Refunds up to this amount are approved without a human |
| `CS_REFUND_WINDOW_DAYS` | `30` | Days after delivery that refunds are allowed |
| `CS_DB_PATH` | `data/support.db` | SQLite file |
| `CS_KB_DIR` | `knowledge_base` | Folder of Markdown help articles |

To use your own help center, put Markdown files in `knowledge_base/`. Each `## Heading` becomes one searchable section.

---

## Tests

The tests use recorded-style fake responses, so they run offline with no API key and cost nothing.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover search ranking, every refund rule, the email check, tool errors, parallel tool calls, refusals, the turn limit, append-only history, API error handling and the HTTP endpoints.

`tests/test_sdk_contract.py` goes one step further: it runs the real Anthropic SDK with only the network replaced by a local stub. That checks the exact JSON body and headers the SDK would send to the Claude API, and that Claude-shaped responses (citations, refusals, server-side fallbacks, API errors) parse correctly. It can't prove the live API accepts the request, so try one real conversation with your own key before you rely on it.

---

## What this MVP leaves out

The full design is in the blueprint docs. This MVP deliberately skips:

| Left out | Where it's designed |
|---|---|
| Vector search (only keyword BM25 here) | [02-architecture.md](../02-architecture.md) |
| Streaming replies | [05-api.md](../05-api.md) |
| Login, multiple companies (multi-tenant), admin dashboard | [01-product.md](../01-product.md), [04-data-model.md](../04-data-model.md) |
| Email and WhatsApp channels, live human takeover | [02-architecture.md](../02-architecture.md) |
| Real order system integration (Shopify, WooCommerce, your own API) | [03-agents.md](../03-agents.md) |
| Evals and monitoring | [09-risks-evals.md](../09-risks-evals.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
