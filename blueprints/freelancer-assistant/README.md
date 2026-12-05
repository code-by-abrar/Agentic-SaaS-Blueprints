# AI Freelancer Assistant

> An assistant for freelancers: paste a job post and get an honest fit score, a list of red flags, and a proposal draft written only from your own profile. You edit the draft and apply on the platform yourself. When you mark it as sent, the assistant reminds you to follow up and drafts the follow-up too.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting and stores your profile and job posts in a local SQLite file. The fit score, the scam checks and the bid guidance are aids, not professional, legal or financial advice: they can miss a scam or misjudge a good job, so read every post yourself. Never automate applying or messaging on a freelance platform; most platforms ban it and close accounts for it. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real users.

| Quick Facts | |
|---|---|
| Category | Emerging markets |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1–2 weeks · Full product: 2–3 months |
| Core stack | FastAPI · PostgreSQL · job queue and scheduler · Claude API · browser extension · Next.js |
| Key concepts | Structured outputs, grounding claims in a user profile, scoring in code instead of the model, scam rules plus LLM review, prompt caching, time zone math, prompt injection from untrusted text, human-in-the-loop sending |
| Monetization | Free tier plus a low-cost monthly plan priced for freelancers in Pakistan; a team plan for small agencies |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Freelancers read dozens of job posts a day on Upwork, Fiverr, LinkedIn and local Facebook groups. Most are a poor fit: the budget is too low, the client wants hours that fall in the middle of the night, or the work is something they don't do.
- Scams aimed at freelancers are common, and new freelancers are the easiest targets: "pay a registration fee", "send your CNIC and bank details", "talk to HR on WhatsApp".
- Generic AI proposal writers make things worse. They produce the same flattering text for everyone, and they invent experience, projects and links the freelancer never had. Clients notice, and a false claim can cost an account.
- Follow-ups get forgotten. A polite note three days later often decides who gets the reply, but nobody tracks it across twenty open proposals.
- Many freelancers in Pakistan work evening and night shifts for clients in the US, UK and Australia. Working out the real overlap across time zones and daylight saving time is easy to get wrong.

## The solution

An assistant that works **for the freelancer**, never for the client:

1. **Starts from your profile.** Skills, portfolio, years of experience, the lowest rate you accept, your working hours and the work you don't take. Every skill and project gets an ID (K1, P1) so the AI can cite it.
2. **Reads a job post in one Claude call** with structured output: what the client needs, each requirement with a quote from the post, the budget, the required hours, red flags, questions the client asked, and a proposal draft.
3. **Checks everything in code before it counts.** Quotes must really be in the post. Evidence must point to real profile items. Budget numbers must appear in their quote. Time zone overlap and the money floor are calculated by code, not by the model.
4. **Scores the fit in code** (skills 50, budget 25, working hours 15, deal-breakers 10) and labels the job strong, possible, weak or avoid. Classic scam signs make a job "avoid" whatever the score, and code rules look for them even when the AI misses them.
5. **Lets you edit the proposal, then checks it again.** Invented links, overstated years, placeholders, a missing phrase the client asked for, or a draft that is too long all block "mark as sent".
6. **Tracks follow-ups.** When you mark a proposal as sent, code schedules reminders on working days. Claude drafts each follow-up; you edit and send it.

```mermaid
flowchart LR
    F[Freelancer] -->|profile once,<br/>then a job post| API[API]
    API --> A[Job analyst<br/>Claude, structured output]
    A --> C[Checks and score<br/>code: quotes, evidence,<br/>money, hours, scam rules]
    C --> E[Freelancer edits<br/>the proposal]
    E --> P[Proposal checks<br/>code: links, years,<br/>placeholders, phrases]
    P -->|applies on the<br/>platform by hand| S[Sent]
    S --> R[Reminders<br/>code: dates]
    R --> W[Follow-up draft<br/>Claude, low effort]
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000>, load the sample profile, and analyse one of the sample job posts in [`mvp/samples/`](mvp/samples/): a good fit, a scam, a lowball offer with a deal-breaker, and a local job priced in rupees. Details: [`mvp/README.md`](mvp/README.md).

Analysing one job post and drafting the proposal costs about **$0.07** on Claude Opus 5.5 (roughly $0.04 to $0.11), and about half of that on Sonnet 5.5. A follow-up draft costs one or two cents ([07-cost.md](07-cost.md)).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Users, features, user stories, what's out of scope and why, market, pricing |
| 2 | [Architecture](02-architecture.md) | Components, the job lifecycle, getting posts in without scraping, the scoring pipeline, reminders |
| 3 | [Agents](03-agents.md) | Why this is two structured calls and not an agent, the prompts, what code decides, the fit score, prompt injection |
| 4 | [Data model](04-data-model.md) | Profiles and their versions, jobs, analyses, proposals, follow-ups; retention and deletion |
| 5 | [API](05-api.md) | Profile, jobs, proposal edits, outcomes, follow-ups, notifications |
| 6 | [Deployment](06-deployment.md) | One small server with a scheduler, and a managed cloud setup |
| 7 | [Cost](07-cost.md) | Cost per job post and per freelancer per month, caching, how to cut it |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Invented claims, missed scams, false "avoid", platform rules, how to measure score and proposal quality |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| The freelancer applies and sends everything by hand; the app never touches the platform | Automated bidding and messaging break the terms of most freelance platforms and get accounts closed. It also removes the one human check that catches a bad draft ([01-product.md](01-product.md#out-of-scope-by-design)) |
| The profile is the only source of claims, and every claim cites an ID | "Never invent experience" can't be left to the prompt. With IDs, code can check that each match points to a real skill or project, and that every link in the proposal is one the freelancer gave ([03-agents.md](03-agents.md#the-checks)) |
| The model extracts facts; code decides the score | A score the model makes up can't be explained or tested. Code turns checked facts into points with a fixed formula, so the same facts always give the same score, and each point has a reason the freelancer can read ([03-agents.md](03-agents.md#the-fit-score)) |
| Money and time zones are calculated in code | The rate floor is the freelancer's rule, not the model's opinion. Time zone overlap with daylight saving time is arithmetic that language models often get wrong |
| Scam signs are found by rules and by the model, and a scam makes the job "avoid" | Rules are cheap, predictable and catch the classic patterns (WhatsApp numbers, fees, CNIC requests) even when the model misses them. The model catches the unusual ones. Only quotes found in the post count |
| One structured-output call per job post, not an agent | The task is fully specified: post and profile in, analysis and draft out. No tools, nothing to explore. One call is cheaper, faster and easy to test ([03-agents.md](03-agents.md#why-not-an-agent)) |
| The profile sits in a cached prompt block | Freelancers look at several posts in one sitting. The instructions and profile are the same for each, so later posts read them from the cache at 5% of the input price ([07-cost.md](07-cost.md#prompt-caching)) |
| Reminder dates are plain date arithmetic in code; Claude only writes the words | Dates must be right every time and cost nothing. A short, low-effort call drafts the message, and code checks it like the proposal |
| Job posts are treated as untrusted text | Posts are written by strangers, and some contain instructions aimed at AI tools. They are data in the prompt, text only in the UI, and an "AI trap" is flagged for the freelancer instead of followed ([03-agents.md](03-agents.md#security-against-prompt-injection)) |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
