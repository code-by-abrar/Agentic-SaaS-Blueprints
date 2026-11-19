# 8. Roadmap

## Phases

| Phase | Time (small team) | Goal | Scope |
|---|---|---|---|
| **0. MVP** | 1–2 weeks | Prove the loop works | This repo's [`mvp/`](mvp/): chat, help-center answers with sources, order lookup, refund policy, tickets |
| **1. Pilot** | 4–6 weeks | One real store using it | Embeddable widget with streaming, URL/PDF ingestion with hybrid search, one store integration (e.g. Shopify), simple agent inbox with takeover, staff login, eval suite v1 |
| **2. SaaS** | 6–8 weeks | Many tenants, self-serve | Multi-tenant with row-level security, onboarding flow, policy settings in the dashboard, billing, analytics + gaps report, rate limits |
| **3. Channels** | 4–6 weeks | Meet customers where they are | Email and WhatsApp, agent-assist drafts, SLAs and assignment rules, CSAT surveys |
| **4. Advanced** | ongoing | Grow | More store integrations, proactive messages (delivery delays), voice channel, per-route model selection backed by evals |

## What to cut

When time is short, cut in this order (last = keep at all costs):

1. Analytics beyond three numbers (conversations, resolution rate, handoff rate)
2. Agent-assist drafts
3. Email channel (keep web; add WhatsApp first in WhatsApp-first markets)
4. Live takeover (a ticket + email reply is enough at first)
5. ~~Citations~~, ~~human handoff~~, ~~policy in code~~, ~~identity checks~~: **never cut these**; they are what make the agent safe to put in front of customers.

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | All tests pass; the eight "things to try" in the MVP README behave as described |
| Pilot start | Eval suite ≥ 50 cases with ≥ 95% policy compliance; security checklist done |
| Pilot success | ≥ 60% resolution without a human for 2 weeks, CSAT not lower than before, zero wrong refunds |
| SaaS launch | Second tenant onboarded without engineering help; tenant-isolation tests pass |

---

## Build it yourself

A 4-week plan for one person, for example as a final year project or a portfolio piece. Start from the MVP in this folder or from scratch.

### Week 1: Foundation
- FastAPI app with PostgreSQL (Docker Compose), Alembic migrations
- Tables: `conversations`, `messages` (append-only), `tickets`
- Basic chat page that calls `POST /api/chat`
- One Claude call with a system prompt; store every message
- **Checkpoint:** you can chat, and the conversation survives a server restart

### Week 2: Knowledge and tools
- Ingest Markdown or HTML help articles: chunk by heading, store in `kb_chunks`
- Search tool with PostgreSQL full-text search; return `search_result` blocks with citations enabled; show sources in the UI
- Order lookup tool with the email check, on a sample orders table
- The agent loop with a turn limit, `is_error` tool results and refusal handling
- **Checkpoint:** answers show sources; wrong email gets "no order found"

### Week 3: Actions and handoff
- Refund tool with the policy as a pure function, plus unit tests for every rule
- Ticket tool; auto-tickets on refusal and turn limit
- A simple inbox page for tickets; button to approve pending refunds
- Offline tests with a fake client (see [`mvp/tests/fakes.py`](mvp/tests/fakes.py))
- **Checkpoint:** the refund over the limit lands in the inbox, and approving it updates the order

### Week 4: Quality and polish
- Add vector search (pgvector) and merge with full-text using RRF
- Eval set of 30+ conversations with expected outcomes; a script that scores them ([09-risks-evals.md](09-risks-evals.md))
- Streaming replies in the chat page
- Deploy on a VPS behind HTTPS with login on the inbox ([06-deployment.md](06-deployment.md))
- **Checkpoint:** demo video + eval score in your README

### Extensions (to make it a strong final year project)
1. **WhatsApp channel** through a WhatsApp Business API provider (sandbox first)
2. **Urdu / Roman Urdu support** measured with its own eval set, including spelling variations ("nahi / nai / nhi")
3. **Gaps report:** cluster unanswered questions and suggest new help articles
4. **Agent-assist mode:** drafts for human agents, with a metric for "sent without edits"
5. **Multi-tenant** with row-level security and a test that proves isolation
6. **Shopify integration** with a development store
7. **Voice:** speech-to-text in, text-to-speech out, for phone-style support

Each extension is a self-contained chapter for a project report: problem, design, implementation, evaluation.
