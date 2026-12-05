# Agentic SaaS Blueprints

Complete, production-minded blueprints for building agentic AI SaaS products: architecture, agents, database, APIs, deployment, costs, risks, and a **runnable MVP** for each.

> [!WARNING]
> **Not production-ready.** Everything here is for learning and prototyping. The MVPs have no login, no rate limiting and use local storage, and AI output can be wrong. Much of this repository was written with AI help (Claude) and has not been independently audited, so verify code, costs and facts yourself before you rely on them. Keep a human in the loop for anything involving money, health, legal matters or personal data. Read the [Disclaimer](DISCLAIMER.md) and [Security Policy](SECURITY.md) before you build anything real.

---

## Why this exists

- Most AI agent tutorials stop at toy demos.
- Most system design guides don't cover agents, LLM costs, guardrails or human approval flows.
- These blueprints go end to end, explain the tradeoffs, and come with code you can run in minutes.

## Blueprints

| Blueprint | Category | Difficulty | What the agent does | MVP |
|---|---|---|---|---|
| [**Customer Support Agent**](blueprints/customer-support/) | Popular | ⭐⭐ | Answers from your help center with sources, checks orders, applies refund policy, hands off to humans | ✅ |
| [**Deep Research Agent**](blueprints/deep-research/) | Popular | ⭐⭐⭐ | Plans the research with you, sends parallel researchers to search and read the web, checks every quote against its page in code, writes a cited report | ✅ |
| [**Code Review Bot**](blueprints/code-review-bot/) | Developer tools | ⭐⭐ | Reviews pull request diffs, comments on the exact lines with real problems, redacts secrets, never approves | ✅ |
| [**Shop Credit Ledger**](blueprints/shop-credit-ledger/) | Emerging markets | ⭐⭐ | Keeps a shop's credit ledger from the shopkeeper's chat messages, asks when a name is ambiguous, confirms big amounts, drafts WhatsApp reminders | ✅ |
| [**Farmer Crop Advisor**](blueprints/farmer-crop-advisor/) | Emerging markets | ⭐⭐ | Reads a crop photo, matches it to an expert-written guide, gives safe first steps in the farmer's language, holds back spray advice when unsure and sends those cases to a human expert | ✅ |
| [**Meeting Assistant**](blueprints/meeting-assistant/) | Popular | ⭐⭐ | Turns a recording or transcript into a summary, decisions and action items, each quoting the transcript and checked by code, for a person to approve | ✅ |
| [**Freelancer Assistant**](blueprints/freelancer-assistant/) | Emerging markets | ⭐⭐ | Scores a job post against your profile in code, flags scams, checks time zone overlap, drafts a proposal that claims only what your profile shows, and reminds you to follow up. Never applies or sends anything | ✅ |
| [**Docs Generator**](blueprints/docs-generator/) | Developer tools | ⭐⭐ | Reads a repository and drafts its README and API reference, then checks every command, path, link and name against the code; export stays locked until nothing contradicts the repo | ✅ |
| [**Voice Receptionist**](blueprints/voice-receptionist/) | Popular | ⭐⭐⭐ | Answers calls for a small business: checks real availability, books, moves and cancels appointments, quotes only list prices, reads every booking back before confirming, and passes the rest to a person as a callback | ✅ |

A new blueprint is planned every week after launch. Want one? [Request a blueprint](../../issues/new?template=blueprint-request.yml).

## What's inside every blueprint

```mermaid
flowchart LR
    P[Product] --> A[Architecture] --> G[Agents] --> D[Data model] --> I[API]
    I --> DE[Deployment] --> C[Cost] --> R[Roadmap] --> RI[Risks & evals] --> Q[Interview Qs]
    G -.-> MVP[Runnable MVP]
```

| File | Contents |
|---|---|
| `README.md` | Overview, Quick Facts, key design decisions |
| `01-product.md` | Users, features, user stories, MVP vs full scope, market, pricing |
| `02-architecture.md` | Components, data flow, diagrams, technology choices |
| `03-agents.md` | Agent loop, tools and risk levels, prompt, guardrails, handoff rules |
| `04-data-model.md` | Tables, ER diagram, indexes, tenant isolation |
| `05-api.md` | Endpoints, auth, streaming, webhooks |
| `06-deployment.md` | Low-cost single server and a cloud setup, CI/CD |
| `07-cost.md` | LLM cost per task, infrastructure cost, how to reduce both |
| `08-roadmap.md` | Phases, what to cut, a 4-week **build it yourself** plan |
| `09-risks-evals.md` | Failure modes and how to test an agent |
| `10-interview.md` | System design interview questions with answers |
| `mvp/` | One core flow you can run with `docker compose up`, with offline tests |

## How to use this repo

- 🎓 **Final year project?** Pick a blueprint and follow its "Build it yourself" plan.
- 💼 **Portfolio?** Run an MVP, extend it with one of the suggested extensions, deploy it.
- 🧠 **Interview prep?** Read the interview questions and try answering before you look.
- 🚀 **Startup idea?** Check the product, cost and risks sections first.

## Quick start (Customer Support MVP)

```bash
git clone https://github.com/code-by-abrar/Agentic-SaaS-Blueprints.git
cd Agentic-SaaS-Blueprints/blueprints/customer-support/mvp
cp .env.example .env            # add your ANTHROPIC_API_KEY
docker compose up --build       # then open http://localhost:8000
```

Every MVP starts the same way: replace `customer-support` with the blueprint's folder name, for example `code-review-bot`.

## Repository layout

```
Agentic-SaaS-Blueprints/
├── blueprints/<name>/      # one folder per blueprint: docs + mvp/
├── templates/              # template for new blueprints
├── DISCLAIMER.md
├── SECURITY.md
├── CONTRIBUTING.md
└── LICENSE
```

## Contributing

Improvements, fixes and new blueprint ideas are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first. Report security issues privately as described in [SECURITY.md](SECURITY.md), not in public issues.

## License

- Code (everything in `mvp/` folders and `.github/`): [MIT](LICENSE)
- Documentation (blueprint Markdown files): [CC BY 4.0](LICENSE-docs.md)

---

If this repo helped you, please ⭐ star it. New blueprints are added regularly.
