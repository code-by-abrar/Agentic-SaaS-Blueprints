# AI Code Review Bot

> A bot that reads every pull request, comments on the exact lines that have real problems (bugs, security holes, missing error handling), and never approves a change on its own.

> [!WARNING]
> **Not production-ready.** This blueprint and its MVP are for learning and prototyping. The MVP has no login, no rate limiting and stores reviews in a local SQLite file. Every diff you submit is sent to the Claude API (after known secret formats are redacted). AI reviews miss problems and are sometimes wrong, so a human still reviews and approves every change. Read the [Disclaimer](../../DISCLAIMER.md) and [Security Policy](../../SECURITY.md) before using any of this on real code.

| Quick Facts | |
|---|---|
| Category | Developer tools |
| Difficulty | ⭐⭐ Beginner–Intermediate |
| Solo build time | MVP: 1 week · Full product: 2–3 months |
| Core stack | FastAPI · PostgreSQL · Redis queue · GitHub App · Claude API |
| Key concepts | Structured outputs, diff parsing and line mapping, policy in code, prompt injection in code, precision over recall, webhooks and background jobs |
| Monetization | Per developer seat per month; free for public repositories |
| Runnable MVP | ✅ [`mvp/`](mvp/) |
| Last reviewed | 2026-11 |

---

## The problem

- Pull requests wait hours or days for a first review, and reviewers are busy people.
- Tired reviewers skim. Real bugs (an unchecked `None`, a SQL string built from user input, an `await` that's missing) slip through while the review argues about naming.
- Many AI review tools are noisy: twenty comments per PR, most of them style nits. Teams mute them within a week.

## The solution

A bot that:

1. **Reviews every pull request within minutes** of it being opened or updated.
2. **Comments on the exact line** where the fix belongs. The diff is parsed by code and every line is numbered, so comments never land in the wrong place.
3. **Reports only problems it is confident about**, ranked by severity, with a hard limit on comments per PR. Fewer, correct comments are the whole product.
4. **Finds committed secrets with plain code** and redacts them before anything is sent to an AI model.
5. **Never approves.** Its strongest verdict is "changes requested". Approving stays a human decision, so no text hidden in a diff can talk the bot into letting a change through.

```mermaid
flowchart LR
    D[Developer opens or<br/>updates a pull request] --> G[GitHub]
    G -->|webhook| S[Review service<br/>queue + workers]
    S --> R[Diff reader<br/>code]
    R --> X[Secret scan<br/>code]
    X --> C[Reviewer<br/>Claude, structured output]
    C --> F[Comment filter + verdict<br/>code]
    F -->|review comments| G
```

---

## Run the MVP in 5 minutes

```bash
cd mvp
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build
```

Open <http://localhost:8000>, load a sample diff and click **Review**. Or review your own changes from the terminal:

```bash
git diff main | docker compose run --rm -T review-bot python -m app.cli -
```

Details and things to try: [`mvp/README.md`](mvp/README.md).

---

## What's inside

| # | Document | What you'll learn |
|---|---|---|
| 1 | [Product](01-product.md) | Users, features, user stories, MVP vs full scope, market, pricing |
| 2 | [Architecture](02-architecture.md) | GitHub App, webhooks, job queue, large pull requests, file context |
| 3 | [Agents](03-agents.md) | Diff reader, reviewer, comment filter, prompt, structured output, prompt injection |
| 4 | [Data model](04-data-model.md) | Installations, repositories, review runs, comments, feedback |
| 5 | [API](05-api.md) | GitHub webhooks, posting a review, dashboard API |
| 6 | [Deployment](06-deployment.md) | GitHub Actions only, one VPS, or AWS |
| 7 | [Cost](07-cost.md) | LLM cost per pull request, per seat, and how to bring it down |
| 8 | [Roadmap](08-roadmap.md) | Phases, what to cut, a 4-week build-it-yourself plan |
| 9 | [Risks & evals](09-risks-evals.md) | False positives, injection, code privacy, a seeded-bug eval set |
| 10 | [Interview questions](10-interview.md) | System design questions with model answers |

---

## Key design decisions

| Decision | Why |
|---|---|
| The diff reader is code, not AI | Code parses the diff, skips lockfiles and binaries, and puts a line number in front of every line. Models are bad at counting lines in raw diffs; they are good at reading numbered ones ([03-agents.md](03-agents.md#the-diff-reader)) |
| Structured outputs, not free text | Comments come back as JSON that must match a schema, so there is nothing to scrape out of prose and nothing to guess |
| Code checks every comment | A comment whose file or line isn't in the diff is dropped. Duplicates are removed, a severity threshold and a per-PR limit are applied |
| Precision over recall | A bot that is right 9 times out of 10 gets read. A bot that posts 20 weak comments gets muted. The prompt asks for confident findings only, and the limits enforce it |
| The verdict is code, and there is no "approve" | A diff can contain text written to manipulate the reviewer. Because the model never chooses the verdict and the bot can't approve, that text can at most add or hide a comment ([09-risks-evals.md](09-risks-evals.md#risks)) |
| Secrets are found and redacted before the AI call | Known key formats are caught every time at no cost, and the secret itself never leaves your machine |
| One reviewer call per pull request in the MVP | Simple and cheap. The full design splits very large PRs per file and can add a second "verifier" pass ([03-agents.md](03-agents.md#why-one-reviewer-call)) |

---

## Build it yourself

A week-by-week plan to build your own version (good for a final year project or portfolio) is in [08-roadmap.md](08-roadmap.md#build-it-yourself).
