# AI Customer Support Agent

> An AI agent that answers customer questions from your help center with sources, checks orders, applies your refund policy, and hands the hard cases to a human with a ready-to-act ticket.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting and stores data in a local SQLite file. AI answers can be wrong, so keep a human in the loop for anything involving money or personal data. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real customers.

| Quick Facts | |
|---|---|
| Category | Popular |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1–2 weeks · Full product: 3–4 months |
| Core stack | FastAPI · PostgreSQL + pgvector · Redis · Claude API · Next.js |
| Key concepts | RAG with citations, tool use, policy-in-code, human handoff, multi-tenant SaaS |
| Monetization | Per-resolved-conversation pricing, or monthly plans by conversation volume |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Most support questions repeat: "Where is my order?", "How do I return this?", "When will my refund arrive?"
- Small teams answer them by hand, slowly, and only during office hours.
- Simple chatbots either can't do anything (no access to orders) or make things up (invent policies, promise refunds).

## The solution

An agent that:

1. **Answers from your own help center only**, and shows the source for every answer.
2. **Takes safe actions** through tools: order status, refunds within policy, tickets.
3. **Keeps money and risk decisions in code.** The refund limit is an `if` statement, not a sentence in a prompt.
4. **Hands off to a human** when the customer asks, when the case is risky, or when it is unsure, and writes a summary so the human doesn't start from zero.

```mermaid
flowchart LR
    C[Customer<br/>web chat · email · WhatsApp] --> A[Support agent<br/>Claude + tools]
    A -->|search| KB[(Help center<br/>hybrid search)]
    A -->|orders, refunds| S[Store systems<br/>Shopify · custom API]
    A -->|handoff| H[Human agent inbox]
    H -->|reply / take over| C
    A --> C
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000>. Details and things to try: [`mvp/README.md`](mvp/README.md).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Users, features, user stories, MVP vs full scope, market |
| 2 | [Architecture](02-architecture.md) | Components, data flow, channels, retrieval pipeline |
| 3 | [Agents](03-agents.md) | Agent loop, tools and their risk levels, prompt, guardrails, handoff rules |
| 4 | [Data model](04-data-model.md) | Tables, ER diagram, multi-tenant isolation |
| 5 | [API](05-api.md) | Public widget API, webhooks, admin API, streaming |
| 6 | [Deployment](06-deployment.md) | Low-cost VPS setup and a full AWS setup |
| 7 | [Cost](07-cost.md) | LLM cost per conversation, infra cost per month, how to measure |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Failure modes, security, how to test an agent |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| One agent with tools, not many agents | Support is a single conversation with a few actions. One agent is cheaper, faster and easier to debug. Add specialists only when one prompt can't hold the job ([03-agents.md](03-agents.md#why-one-agent)) |
| Policy in code | Refund limits, return windows and identity checks are enforced by tools, so no wording from a customer can change them |
| Citations on every factual answer | Customers and support managers can check where an answer came from; answers without a source are a signal to escalate |
| Hybrid search (keywords + vectors) | Keywords catch exact terms like order IDs and product names; vectors catch paraphrases ([02-architecture.md](02-architecture.md#retrieval-pipeline)) |
| Human handoff is a feature, not a failure | The goal is resolved customers, not a high bot-only rate. A good handoff with a summary is a win |
| Append-only conversation history | Model responses (including thinking blocks) are stored exactly as returned and never edited |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
