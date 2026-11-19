# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph GitHub
        PR[Pull request]
        API[GitHub REST API]
    end

    subgraph Service["Review service"]
        WH[Webhook receiver<br/>verifies signature, answers 202]
        Q[(Job queue<br/>Redis)]
        W[Review workers]
        DR[Diff reader + secret scan<br/>code]
        CTX[Context builder<br/>changed files, guidelines]
        RV[Reviewer<br/>Claude]
        FL[Comment filter + verdict<br/>code]
        PO[Poster<br/>GitHub review]
        DB[(PostgreSQL)]
        DASH[Dashboard + settings]
    end

    LLM[Claude API]

    PR -->|pull_request event| WH
    WH --> Q
    Q --> W
    W --> DR
    W --> CTX
    CTX -->|file contents| API
    DR --> RV
    CTX --> RV
    RV <--> LLM
    RV --> FL
    FL --> PO
    PO -->|create review| API
    W --> DB
    DASH --> DB
```

## Components

| Component | Responsibility | Notes |
|---|---|---|
| **GitHub App** | Identity of the bot; gets webhooks and short-lived tokens per installation | Permissions: pull requests read and write, checks read and write, contents read, metadata read. Nothing else |
| **Webhook receiver** | Checks the `X-Hub-Signature-256` HMAC, records the delivery ID, puts a job on the queue, answers `202` | Must answer within GitHub's webhook timeout of 10 seconds, so it never reviews inline |
| **Job queue** | Holds review jobs; retries with backoff | Redis (RQ, Celery or arq). One job per pull request head commit |
| **Review worker** | Runs one review: fetch diff, build context, call Claude, filter, post | Stateless; scale by adding workers |
| **Diff reader** | Parses the diff, skips ignored files, numbers every line, lists commentable lines | Pure code, unit tested. Same module as the MVP's `diff.py` |
| **Secret scan** | Finds known secret formats in added lines and redacts them everywhere | Runs before any model call |
| **Context builder** | Adds the full content of changed files (around the hunks), `REVIEW_GUIDELINES.md` and repository settings | Trimmed to a token budget per review |
| **Reviewer** | One Claude call per review chunk, structured output | See [03-agents.md](03-agents.md) |
| **Comment filter** | Keeps comments on real diff lines, removes duplicates and suppressed patterns, applies limits, picks the verdict | Pure code |
| **Poster** | Creates one GitHub review with all line comments, updates the status check | Idempotent per head commit |
| **PostgreSQL** | Installations, repositories, settings, review runs, comments, feedback, usage | See [04-data-model.md](04-data-model.md) |
| **Dashboard** | Settings per repository, review history, cost, acceptance rate | GitHub sign-in |

## Request flow: one pull request update

```mermaid
sequenceDiagram
    participant GH as GitHub
    participant WH as Webhook receiver
    participant Q as Queue
    participant W as Worker
    participant C as Claude
    participant DB as PostgreSQL

    GH->>WH: pull_request (synchronize), signed
    WH->>WH: verify HMAC, skip if delivery ID seen
    WH->>Q: enqueue repo, PR number, head SHA
    WH-->>GH: 202 Accepted
    Q->>W: job
    W->>DB: review run for head_sha exists? (stop if yes)
    W->>GH: GET pull request diff + changed files (installation token)
    W->>W: diff reader, secret scan, context, token budget
    W->>C: review request (streaming, structured output)
    C-->>W: JSON comments + summary
    W->>W: filter comments, decide verdict
    W->>GH: POST review (COMMENT or REQUEST_CHANGES) + status check
    W->>DB: save run, comments, usage
```

Two details matter here:

- **Idempotency.** GitHub can deliver the same webhook twice, and a developer can push three times in a minute. The delivery ID stops duplicates at the door, and the `(repository, pull request, head_sha)` key stops two reviews of the same commit. When a newer commit arrives while an older one is still queued, the older job is cancelled.
- **The poster runs last.** If the Claude call fails or times out, nothing half-finished is posted. The job retries; after the last retry the status check says "review failed" so nobody waits for a review that won't come.

## Large pull requests

Most pull requests are small. A few are huge (a dependency bump with a lockfile, a generated client, a big refactor). The worker handles size in steps:

1. **Skip what nobody reviews**: lockfiles, minified files, snapshots, binaries, deleted files, paths in the repository's ignore list.
2. **Budget the rest.** Estimate tokens for each file's diff plus context (the token counting endpoint gives exact numbers). Up to the budget (for example 60,000 tokens), everything goes in one call.
3. **Split above the budget.** Group files into chunks that each fit the budget, keeping files from the same directory together. Review chunks in parallel, then merge comments and write one summary from the chunk summaries.
4. **Prioritize when even that is too much.** Source files before tests, tests before docs; files with the most added lines first. Say clearly in the summary which files weren't reviewed.

### Incremental re-review

When new commits arrive, review only what changed since the last reviewed commit (GitHub's compare endpoint between the two head SHAs), but keep the full pull request diff as context. Comments from the previous run on lines that no longer exist are marked outdated by GitHub automatically; the bot doesn't repeat a comment it already made on the same unchanged line.

## Context beyond the diff

A diff alone hides a lot: the function being called, the type of a variable, whether a check already happens a few lines up. The context builder adds, within the token budget:

| Context | Why | Cost control |
|---|---|---|
| The full new version of each changed file | Shows surrounding code and imports | Only files under a size limit; otherwise 100 lines around each hunk |
| `REVIEW_GUIDELINES.md` from the default branch | Team rules | Read from the base branch, not the PR branch, so a PR can't change its own rules |
| Repository settings (language, frameworks) | Better advice | Small, cacheable |
| Related files (tests for a changed module, callers of a changed function) | Catch breaking changes | Optional, later phase; found with a code search index |

Put the stable parts (system prompt, guidelines, settings) first and the pull request content last. That order lets prompt caching reuse the stable prefix across reviews of the same repository ([07-cost.md](07-cost.md)).

## Technology choices

| Choice | Picked | Alternatives and when to pick them |
|---|---|---|
| Integration | GitHub App | A personal access token is fine for one repository you own, but an App gets per-installation tokens that expire after an hour and fine-grained permissions |
| API | FastAPI | Any web framework; the webhook receiver is tiny |
| Queue | Redis + a worker library | SQS or Cloud Tasks on a managed cloud; a database table with `SKIP LOCKED` at low volume |
| Database | PostgreSQL | Anything relational; the data is small |
| Model | Claude Opus 5.5 at `high` effort | Cheaper models per repository after evals ([07-cost.md](07-cost.md)) |
| Output format | Structured outputs (`output_config.format`) | Tool use if the reviewer needs to fetch more files itself during the review ([03-agents.md](03-agents.md#letting-the-reviewer-ask-for-more-context)) |

## Scaling notes

- **Workers scale horizontally.** A review is one or a few model calls plus some GitHub API calls; a single worker handles many reviews per hour. Concurrency is limited by the Claude rate limit and GitHub's rate limit per installation, not by CPU.
- **Respect GitHub rate limits.** Installation tokens have an hourly request budget. Cache file contents per commit SHA, and read the rate limit headers before bursts.
- **Respect model rate limits.** Put a per-organization concurrency limit on the queue so one big organization's burst doesn't block small ones.
- **Long calls need streaming.** A high-effort review of a large diff can take minutes. Streaming keeps the HTTP connection alive; the worker's job timeout should be longer than the slowest review you allow.
