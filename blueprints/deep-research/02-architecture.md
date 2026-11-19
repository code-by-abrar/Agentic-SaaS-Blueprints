# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph Clients
        WEB[Web app<br/>Next.js]
        EXT[Browser extension · Slack]
    end

    subgraph Core["Core services (FastAPI)"]
        API[Job API<br/>create · approve · progress · export]
        ORC[Orchestrator worker<br/>runs one job end to end]
        RW[Research workers<br/>one per sub-question]
        EV[Evidence checker<br/>URL fetched? quote on page?]
        WR[Writer<br/>report + citations]
        EXP[Export service<br/>PDF · Docs]
    end

    subgraph Data
        PG[(PostgreSQL<br/>jobs · tasks · sources · findings)]
        RD[(Redis<br/>job queue · progress pub/sub)]
        S3[(Object storage<br/>page snapshots · transcripts · exports)]
    end

    subgraph External
        CL[Claude API<br/>web search + web fetch run here]
    end

    WEB & EXT --> API
    API --> PG
    API -->|enqueue job| RD
    RD --> ORC
    ORC -->|fan out| RW
    RW <--> CL
    RW --> EV --> PG
    ORC --> WR
    WR <--> CL
    WR --> PG
    ORC -->|progress events| RD
    RD -->|SSE| API
    RW --> S3
    API --> EXP --> S3
```

The web searching and page fetching happen **inside the Claude API** (server-side tools). Our servers never crawl the web themselves, which removes a whole class of problems: scrapers, proxies, robots.txt handling, blocked IPs and a separate search API bill.

## Components

| Component | Responsibility | Notes |
|---|---|---|
| **Job API** | Create a plan, approve or edit it, read progress and results, export | Stateless; every call is scoped to the user's team |
| **Planner** | One structured-output call: sub-questions, title, assumptions | Runs inside the API request (a few seconds); nothing is searched yet |
| **Orchestrator** | Runs one approved job: starts researchers in parallel, waits, checks evidence, calls the writer, saves the report | A queue worker (RQ, Celery, Arq). One job per worker slot |
| **Research worker** | One sub-question: Claude with web search, web fetch and a `submit_findings` tool, in a loop that handles `pause_turn` | Runs as a thread or a child task of the orchestrator |
| **Evidence checker** | Keeps a finding only if the URL was fetched in this run and the quote is on the page | Pure code, no model. The most important component for trust |
| **Writer** | Streams the report from checked quotes; citations come back as API objects | One call per report |
| **Progress events** | "Searched: …", "Read: …", "Done: 6 checked findings" | Written to the job log and published on Redis for the live view |
| **Export service** | Markdown, PDF, Google Docs, share links | Renders from stored report + sources |

## Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> awaiting_approval: POST /research (planner runs)
    awaiting_approval --> queued: user approves (maybe edits) the plan
    awaiting_approval --> [*]: user abandons it (nothing spent but one call)
    queued --> researching: a worker picks it up
    researching --> writing: at least one checked finding
    researching --> failed: no checked findings at all
    writing --> done: report saved
    writing --> failed: writer error or refusal
    researching --> failed: server restart / timeout
```

Two rules make the lifecycle safe:

1. **Approval is an atomic state change.** `UPDATE jobs SET status='queued' WHERE id=? AND status='awaiting_approval'`. A double click or two tabs can't start the same job twice (and pay twice).
2. **No job stays "running" forever.** On startup (and on a timer in production), jobs left in a running state by a crash are marked failed with a clear reason. In production, a heartbeat column and a job timeout do the same while the server is up.

## Request flow: one research job

```mermaid
sequenceDiagram
    participant U as User
    participant A as Job API
    participant P as Planner (Claude)
    participant O as Orchestrator
    participant R as Researchers (Claude + web tools)
    participant E as Evidence check
    participant W as Writer (Claude)

    U->>A: POST /research {question}
    A->>P: question (structured output)
    P-->>A: title, assumptions, sub-questions
    A-->>U: plan (status: awaiting_approval)
    U->>A: POST /research/{id}/start {edited sub-questions}
    A-->>U: 202 Accepted
    A->>O: enqueue job
    par one researcher per sub-question
        O->>R: sub-question + context
        loop until submit_findings (with pause_turn resumes)
            R->>R: web_search / web_fetch (server-side)
        end
        R-->>O: findings (claim, url, quote) + fetched pages
        O->>E: check each finding
    end
    E-->>O: checked findings, drop counts
    O->>W: checked quotes as search_result blocks
    W-->>O: report text + citation objects (streamed)
    O-->>U: progress events, then the report
```

## The evidence pipeline

This is the part that makes the product trustworthy, so it is worth understanding in detail.

```mermaid
flowchart LR
    F[Finding from researcher<br/>claim · url · quote] --> Q1{URL fetched<br/>in this run?}
    Q1 -->|no| D1[drop: not_fetched]
    Q1 -->|yes| Q2{Text page?}
    Q2 -->|no, e.g. PDF| K2[keep, marked<br/>'quote not checked']
    Q2 -->|yes| Q3{Quote found<br/>on the page?}
    Q3 -->|no| D2[drop: quote_not_found]
    Q3 -->|yes| K1[keep, checked]
    K1 & K2 --> S[Group by page<br/>number the sources]
    S --> WR[Writer input:<br/>one search_result per page,<br/>one text block per quote]
```

How each check works ([`mvp/app/evidence.py`](mvp/app/evidence.py)):

| Check | How | Why |
|---|---|---|
| URL was fetched | The researcher's responses contain `web_fetch_tool_result` blocks with the page URL and text. A finding's URL must match one (after normalising: lowercase host, no fragment, no trailing slash; both the requested and the redirected URL count) | Stops invented URLs and "I'm sure this site says…" findings based only on search snippets |
| Quote is on the page | Both texts are normalised (case, whitespace, curly quotes, dashes, Markdown markers) and the quote must appear as a substring. An ellipsis splits a quote into parts that must appear in order | Stops paraphrases dressed up as quotes, and invented numbers |
| Not a duplicate, within the limit | Same page + same quote is kept once; at most N findings per researcher | Keeps the writer's input small and focused |
| PDFs | Fetched PDFs come back as base64, so the MVP can't check the quote and marks it "not checked". The full product extracts PDF text and checks it too | Honest labelling instead of a false "verified" |

Then the **writer** receives each page as a `search_result` block whose content is the checked quotes, one text block per quote, with citations enabled. When the writer uses a quote, the API attaches a `search_result_location` citation pointing to that exact block. Code turns citations into `[n]` markers and builds the source list. The model never types a URL or a citation number.

What this does **not** guarantee: that the page is right, that the quote supports the claim the writer makes with it, or that the writer didn't add an uncited sentence. Those are covered by citation coverage, source rules, and evals ([09-risks-evals.md](09-risks-evals.md)).

## Technology choices

| Need | Choice | Why | Alternatives |
|---|---|---|---|
| API and workers | Python + FastAPI, a Redis-backed queue | Best LLM SDK support; long jobs belong in workers, not in request handlers | Node.js + BullMQ |
| LLM | Claude (default `claude-opus-5-5` for every role) | Strong planning and tool use, built-in web tools, citations for search results, server-side refusal fallbacks | A cheaper model for researchers only after evals ([07-cost.md](07-cost.md)) |
| Web search and page reading | Claude's server-side `web_search` and `web_fetch` tools | No search API key, no scraper; budgets and domain rules are tool settings; dynamic filtering trims results before they reach the context | A search API (e.g. a commercial web search API) as a custom tool when you need a specific index, academic databases or your own documents |
| Database | PostgreSQL | Jobs, sources and findings are relational; full-text search over the report library; row-level security for teams | — |
| Snapshots | Object storage (S3-compatible) | Keep the fetched page text and worker transcripts per job, so citations can be re-checked later even if the page changes | Store in PostgreSQL (fine at small scale; the MVP does this for transcripts) |
| Live progress | Server-Sent Events over Redis pub/sub | One-way stream is all the UI needs; works through proxies | WebSockets, or polling (the MVP polls) |
| Frontend | Next.js | Report reader, evidence view, plan editor | Any SPA framework |
| Observability | OpenTelemetry traces per job: one span per model call and per tool use | You need to see where time and tokens go in a 10-call job | Vendor APM |

### Server-side web tools vs your own search tool

| | Server-side `web_search` / `web_fetch` | Your own search API as a custom tool |
|---|---|---|
| Setup | Add two tool definitions | API key, client code, HTML-to-text, error handling |
| Where it runs | Anthropic runs the loop; one API request can contain several searches and fetches | Every search is a round trip through your code |
| Control | `max_uses`, `allowed_domains` / `blocked_domains`, `max_content_tokens`, user location | Anything you want: ranking, private indexes, paywalled sources you have access to |
| Cost | $10 per 1,000 searches plus tokens; fetch has no extra fee | The search API's price plus tokens |
| Long loops | Can stop with `stop_reason: "pause_turn"`; you resend to continue | You control every step |

Start with the server-side tools. Add a custom search tool next to them when a team needs a specific source (academic papers, news archives, an internal wiki).

## Scaling notes

- **The unit of work is a job, and jobs are slow** (2 to 10 minutes). Size workers by concurrent jobs, not requests per second. A small server runs a few jobs at once; most time is spent waiting on the Claude API.
- **Parallelism inside a job** is bounded (`DR_PARALLEL_TASKS`), so one big job can't use up the account's rate limit. Add a per-team concurrency limit in production.
- **Rate limits:** a job makes bursts of long requests. Use the SDK's retries, a global semaphore per API key, and queue jobs rather than failing them on a 429.
- **Prompt caching** helps the researchers most: when a researcher continues (after `pause_turn` or a nudge), the system prompt, tools and earlier blocks are cache reads. The planner's and writer's system prompts are short, so caching does little there.
- **Storage grows with transcripts** (fetched pages are large). Keep transcripts in object storage with a retention period; keep only sources, findings and the report in PostgreSQL.
