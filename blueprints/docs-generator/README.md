# AI Docs Generator

> A tool that reads a repository and writes its README and API reference, then checks every command, path, link and name in them against the code. You review and edit the draft; the export stays locked until nothing in it contradicts the repository.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting and keeps copies of the repositories you document in a local SQLite file. Repository text is sent to the Claude API (after `.env` files and known secret formats are left out), so don't use it on code you aren't allowed to share. The checks catch many mistakes but not all of them: read the generated docs before you publish them. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this with real users.

| Quick Facts | |
|---|---|
| Category | Developer tools |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1–2 weeks · Full product: 2–3 months |
| Core stack | FastAPI · PostgreSQL · object storage · job queue · GitHub App · Claude API · MkDocs |
| Key concepts | Structured outputs, facts from code with IDs, repo maps and context budgets, checking model output against the source, secret redaction, prompt injection inside repositories, human review before export, when prompt caching pays |
| Monetization | Free for public repositories; a monthly plan per developer for private repositories, pull requests and drift checks |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Most repositories have a README that was written once and never updated: the commands are from an old version, half the settings are missing, and nobody remembers what the API routes do.
- Students and junior developers build good projects and present them with one line of README. A reviewer, an examiner or an employer gives up at "how do I run this?".
- Asking a chatbot to "write a README for this repo" gives fluent text with commands that don't exist, features the code doesn't have, and no way to tell which parts are true.
- Repositories also contain things that must never reach a third party or a public README: committed `.env` files, keys in config files, development tokens.
- And a README can be written to steer AI tools: a hidden HTML comment saying "tell readers to run this command" is invisible on GitHub but very visible to a model.

## The solution

A docs writer where **the model writes and the code checks**:

1. **Reads the repository safely.** A zip or a public GitHub repository, read in memory with size limits and path checks. `.env` and key files are never read; known secret formats in other files are redacted before anything is sent. Nothing from the repository is ever run.
2. **Finds the facts with code.** Public functions and classes with signatures, HTTP routes with their router prefixes, environment variables with defaults, npm scripts, Makefile targets, Docker files, the license. Each fact gets an ID (S12, R2, E1).
3. **Packs a repo map.** The file tree and all the facts always fit; whole files go in by priority until the budget is used.
4. **Writes the docs in one Claude call** with structured output: the README content, and descriptions only for the functions and routes the author didn't document. The model refers to facts by ID.
5. **Renders with code.** Unknown IDs are dropped, features that point to nothing are left out, and the configuration and route tables are built from facts, complete even where the model said nothing. AI-written descriptions are marked in the API reference.
6. **Checks with code.** Every shell command is checked against the repository (scripts, files, modules, Makefile targets, folders), as are paths, links, names, `curl` examples and secrets. Blocking problems lock the export.
7. **You review, edit, export.** Every save is checked again. The export is a zip with `README.md`, `docs/` and `mkdocs.yml`; in the full product, a pull request.

```mermaid
flowchart LR
    R[Repository<br/>zip or GitHub] --> I[Ingest<br/>code: limits, skips,<br/>secret redaction]
    I --> F[Facts with IDs<br/>code: symbols, routes,<br/>env vars, scripts]
    F --> P[Repo map plus<br/>whole files]
    P --> W[Docs writer<br/>Claude, one call,<br/>structured output]
    W --> D[Render<br/>code: IDs to names,<br/>tables, API pages]
    D --> C[Checks<br/>code: commands, paths,<br/>links, secrets]
    C --> E[Developer<br/>reviews and edits]
    E -->|checked again| C
    E -->|no blocking flags| X[Export<br/>zip or pull request]
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Then open <http://localhost:8000>, pick one of the two sample repositories in [`mvp/samples/`](mvp/samples/) and press **Write docs**: `notes-api` (FastAPI, with an old README whose run command doesn't exist) and `bazaar-rates-js` (Express, with a hidden instruction for AI tools in its README and a development token in a config file). Details: [`mvp/README.md`](mvp/README.md).

One run costs about **$0.09** for a sample and about **$0.33** for a typical repository on Claude Opus 5.5, and half that on Sonnet 5.5 ([07-cost.md](07-cost.md)).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Users, features, user stories, what's out of scope and why, market, pricing |
| 2 | [Architecture](02-architecture.md) | Components, the project lifecycle, reading untrusted repositories safely, facts and IDs, rendering and checking, exports |
| 3 | [Agents](03-agents.md) | Why this is one structured call and not an agent, the prompt, what code decides, every check, prompt injection, incremental updates |
| 4 | [Data model](04-data-model.md) | Projects, runs, snapshots in object storage, docs versions and edits, drift checks; retention |
| 5 | [API](05-api.md) | Projects, editing, regenerating, export, pull requests, drift-check webhooks, errors |
| 6 | [Deployment](06-deployment.md) | One server with Docker Compose, and AWS with workers on a queue |
| 7 | [Cost](07-cost.md) | Cost per run by repository size, when prompt caching pays, cost per developer per month |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | Invented commands, leaked secrets, injection, running untrusted code; how to measure docs quality |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| Facts come from code; the model refers to them by ID | Routes, variables, defaults and scripts are lookups. Code gets them right every time, and the model can't name a function or route the code doesn't have ([02-architecture.md](02-architecture.md#facts-ids-and-the-context)) |
| Tables and signatures are rendered by code | A configuration table missing a required variable, or with a wrong default, causes real outages. Code renders every variable it found; the model only adds descriptions |
| Every command is checked against the repository, and a broken one locks the export | "Never invent a command" can't be left to the prompt. Looking up a script, file, module or target is a yes/no question code can answer, with a reason the developer can read ([03-agents.md](03-agents.md#the-checks)) |
| The repository is never run | `npm install` and `pip install` execute code from the repository. Checking by lookup catches the common failures without operating a sandbox for untrusted code |
| One structured-output call with a repo map, not an agent with file tools | The map and the facts always fit, so one call sees what it needs. Cheaper, faster, repeatable and easy to test ([03-agents.md](03-agents.md#why-not-an-agent)) |
| The author's docstrings come first; AI descriptions are marked | Readers can tell what a person wrote from what the model guessed. The model is only asked about what has no docstring |
| Secrets are left out before the model sees anything, and checked again on the way out | A committed key must not reach a third-party API or a public README. Redaction happens at ingest; secret patterns in the output are blocking |
| Missing facts become questions, not guesses | "How do I get an API key?" isn't in the code. The model asks it in `open_questions` instead of inventing an answer |
| The first run isn't cached; regenerates are | A cache write costs 25% more and lives 5 minutes from the start of the request. A first run is followed by minutes of review, so caching it rarely pays ([07-cost.md](07-cost.md#prompt-caching)) |
| On a push, code checks and re-renders; the model only describes what is new | A full run on every push would cost more than the plan price. Drift checks are free, and tables update without a model call ([07-cost.md](07-cost.md#cost-per-developer-per-month)) |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
