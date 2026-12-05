# AI Farmer Crop Advisor

> An agent that looks at a farmer's photo of a sick crop, matches it against an expert-written crop guide, and answers in the farmer's language with safe first steps. Treatment comes from the guide, not from the model, and anything uncertain goes to a human agriculture expert.

> [!WARNING]
> **Not production-ready, and not agricultural advice.** This blueprint and its MVP are for learning and prototyping. A wrong diagnosis or a wrong spray can destroy a crop, waste a farmer's money, poison people or animals, and build pest resistance. The MVP's crop guide is sample data that **no agronomist has reviewed**. The MVP has no login, no rate limiting and stores photos in a local SQLite file. A real service needs plant protection experts to write the guide and review cases, and must follow local pesticide rules. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real farmers.

| Quick Facts | |
|---|---|
| Category | Emerging markets |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1–2 weeks · Full product: 4–6 months (most of it is the crop guide and the expert workflow, not code) |
| Core stack | FastAPI · PostgreSQL · object storage · Claude API (vision) · WhatsApp Business API · speech-to-text |
| Key concepts | Vision agents, the model sees and the code advises, confidence-gated advice, human expert review, photo privacy (EXIF/GPS), image token cost, safety filters on output |
| Monetization | Paid by organisations, not farmers: extension departments, cooperatives, contract-farming companies (sugar, seed, dairy), crop insurers, NGOs. Free for farmers |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Agriculture is a large part of Pakistan's economy and jobs, and most farms are small. When a crop gets sick, the farmer has days, sometimes hours, to act.
- Extension officers are few and far apart. The nearest advice is usually the pesticide dealer, who earns more when the farmer sprays more.
- The results: the wrong spray for the problem, too much of it, mixtures of several products "to be safe", and nothing at all for problems that sprays can't fix (viruses, nutrient deficiencies). Money is lost, pests become resistant, and people get sick.
- Farmers already take photos and send WhatsApp voice notes. Many can't read long text comfortably, and few will install a new app.

## The solution

An agent that:

1. **Looks at the photo** the farmer sends (WhatsApp in the full product, a web page in the MVP), asks for a better one when it can't see clearly, and asks which crop it is when unsure.
2. **Matches what it sees against a crop guide** written by plant protection experts: signs, look-alikes, first steps, treatment. It can only choose problems in the guide, or say "unknown".
3. **Says how sure it is**, and the code uses that: spray advice only at high confidence, everything else as safe first steps plus an expert review.
4. **Sends hard cases to a human expert**, with the photos, the farmer's words and what the model saw, and brings the expert's answer back into the same chat.
5. **Never writes a dose.** Doses come from the product label and the expert. A filter on the reply makes sure.

```mermaid
flowchart LR
    F[Farmer<br/>photo · voice note · text] --> P[Photo checks<br/>resize · strip GPS]
    P --> A[Advisor agent<br/>Claude vision + tools]
    A -->|signs to compare| G[(Crop guide<br/>written by experts)]
    A -->|diagnosis + confidence| R{Advice rules<br/>in code}
    R -->|sure, safe| C[Advice card<br/>steps · treatment · safety]
    R -->|unsure / serious| E[Expert queue<br/>human agronomist]
    E -->|answer| F
    C --> F
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000> and send a photo of a leaf with the crop name. Details and things to try: [`mvp/README.md`](mvp/README.md).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Farmers, experts and funders, features, user stories, MVP vs full scope, who pays |
| 2 | [Architecture](02-architecture.md) | WhatsApp photo flow, photo pipeline, voice notes, expert console, technology choices |
| 3 | [Agents](03-agents.md) | Vision agent loop, tools, the crop guide, confidence gating, the dose filter, prompt |
| 4 | [Data model](04-data-model.md) | Photos in object storage, cases and reviews, guide versions, privacy and retention |
| 5 | [API](05-api.md) | Chat API, WhatsApp webhook, expert API, errors |
| 6 | [Deployment](06-deployment.md) | Low-cost VPS setup and a cloud setup, photo storage, backups |
| 7 | [Cost](07-cost.md) | Image tokens, cost per diagnosis, why expert time costs more than the model |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Misdiagnosis, unsafe advice, overconfidence, building a labelled photo eval set |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| The model sees, the code advises | Vision models are good at "these are yellow pustules in stripes" and at matching that to a description. They are not a safe source of pesticide names and doses. Treatment text comes from the guide, word for word ([03-agents.md](03-agents.md#what-the-model-decides-and-what-the-code-decides)) |
| A closed list of problems | The model can only diagnose what the guide covers, or say "unknown". An open-ended diagnosis sounds confident whether or not it's right |
| Confidence gates the advice | A medium-confidence "yellow rust" gets safe first steps and an expert review, not a spray recommendation. The cost of asking an expert is hours; the cost of a wrong spray is a season |
| Some problems always need an expert | Viruses, threshold-based pests and easily confused diseases are marked `refer_always` in the guide, so agronomists decide, not the prompt |
| A filter on the reply | Prompts can be ignored. A deterministic check for numbers with units ("200 ml", "1 bag") means a dose from the model never reaches the farmer |
| Strip photo metadata first | Phone photos carry the farm's GPS location and the phone model. Nobody needs them for a diagnosis |
| Paid by organisations, independent of input sellers | Farmers rarely pay for advice. If a pesticide company pays, the advice will drift toward more spraying; the business model is part of the safety design ([01-product.md](01-product.md#who-pays)) |
| One agent with three tools | One conversation, one photo set, a few steps. Splitting it would add cost and latency without better answers ([03-agents.md](03-agents.md#why-one-agent)) |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
