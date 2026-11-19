# <Blueprint Name>

> <One sentence: what the agent does and for whom.>

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting and stores data locally. AI output can be wrong, so keep a human in the loop for <the risky decisions in this domain>. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real users.
<!-- For medical, legal, financial or farming topics, add: "Nothing here is <medical/legal/financial/agricultural> advice." -->

| Quick Facts | |
|---|---|
| Category | <Popular / Emerging markets / Developer tools> |
| Difficulty | <⭐⭐ Beginner–Intermediate> |
| Solo build time | MVP: <x weeks> · Full product: <x months> |
| Core stack | <FastAPI · PostgreSQL · Claude API · ...> |
| Key concepts | <3–5 concepts a reader will learn> |
| Monetization | <how a business would charge for it> |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | <YYYY-MM> |

---

## The problem

<!-- 3–4 bullets: who has the problem, what they do today, why that hurts. -->

## The solution

<!-- Numbered list of what the agent does. Then one small Mermaid flowchart of the whole system. -->

```mermaid
flowchart LR
    U[User] --> A[Agent<br/>Claude + tools]
    A --> X[(Data / systems)]
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000>. Details: [`mvp/README.md`](mvp/README.md).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | |
| 2 | [Architecture](02-architecture.md) | |
| 3 | [Agents](03-agents.md) | |
| 4 | [Data model](04-data-model.md) | |
| 5 | [API](05-api.md) | |
| 6 | [Deployment](06-deployment.md) | |
| 7 | [Cost](07-cost.md) | |
| 8 | [Roadmap](08-roadmap.md) | |
| 9 | [Risks & evals](09-risks-evals.md) | |
| 10 | [Interview questions](10-interview.md) | |

---

## Key design decisions

| Decision | Why |
|---|---|
| <decision> | <why, and when you'd choose differently> |

---

## Build it yourself

A week-by-week plan is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
