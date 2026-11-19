# 2. Architecture

## System overview

```mermaid
flowchart TB
    subgraph Channels
        W[Web chat widget<br/>JS embed]
        E[Email<br/>inbound webhook]
        WA[WhatsApp<br/>Business API provider]
    end

    subgraph Core["Core services (FastAPI)"]
        GW[Channel gateway<br/>normalizes messages]
        AG[Agent service<br/>agent loop]
        TL[Tool layer<br/>policy checks · audit log]
        RT[Retrieval service<br/>hybrid search]
        IN[Ingestion workers<br/>crawl · parse · chunk · embed]
    end

    subgraph Apps
        IB[Agent inbox<br/>Next.js]
        AD[Admin dashboard<br/>Next.js]
    end

    subgraph Data
        PG[(PostgreSQL<br/>+ pgvector)]
        RD[(Redis<br/>sessions · rate limits · queue)]
        S3[(Object storage<br/>uploads · attachments)]
    end

    subgraph External
        CL[Claude API]
        EMB[Embedding model]
        ST[Store APIs<br/>Shopify · WooCommerce · custom]
    end

    W & E & WA --> GW --> AG
    AG <--> CL
    AG --> TL
    TL --> RT
    TL --> ST
    TL --> PG
    RT --> PG
    IN --> EMB
    IN --> PG
    IN --> S3
    AG --> RD
    IB & AD --> PG
    IB -->|takeover / reply| GW
```

## Components

| Component | Responsibility | Notes |
|---|---|---|
| **Chat widget** | Small JS bundle loaded with one `<script>` tag. Shows streaming replies, sources, "talk to a person" button | Served from a CDN. Talks to the public API with a per-tenant public key |
| **Channel gateway** | Turns web, email and WhatsApp messages into one internal format; sends replies back on the right channel | Email: inbound webhook from your email provider. WhatsApp: webhook from a WhatsApp Business API provider |
| **Agent service** | Runs the agent loop for one customer message: call Claude, run tools, repeat, return the reply | Stateless; conversation history lives in PostgreSQL |
| **Tool layer** | Executes tool calls. Enforces identity checks and policies, writes an audit log row for every call | The only place that touches store systems |
| **Retrieval service** | Hybrid search over the tenant's knowledge base; returns citable chunks | PostgreSQL full-text + pgvector |
| **Ingestion workers** | Background jobs: crawl help center URLs, parse PDFs/Docs, chunk, embed, store; re-sync on a schedule | Redis-backed queue (e.g. RQ, Celery or Arq) |
| **Agent inbox** | Human agents see handed-off conversations, summaries, pending refunds; take over or reply | Real-time updates over WebSocket/SSE |
| **Admin dashboard** | Knowledge sources, policies, widget branding, analytics, gaps report, team, billing | Next.js |

## Request flow: one customer message

```mermaid
sequenceDiagram
    participant C as Customer (widget)
    participant G as Gateway
    participant A as Agent service
    participant M as Claude
    participant T as Tool layer
    participant DB as PostgreSQL

    C->>G: message
    G->>DB: load conversation (tenant-scoped)
    G->>A: run turn
    loop up to N turns
        A->>M: system + tools + history
        M-->>A: tool_use blocks
        A->>T: execute (identity + policy checks)
        T->>DB: audit log
        T-->>A: tool results
    end
    M-->>A: final text + citations (streamed)
    A-->>C: stream tokens + sources
    A->>DB: append turn (one transaction)
    alt handoff
        A->>DB: create ticket + summary
        DB-->>C: "A team member will join"
    end
```

Two properties matter most:

1. **The turn is saved as one transaction.** If the API fails mid-turn, nothing partial is saved, so history is never left with a tool call that has no result.
2. **History is append-only.** Responses are stored exactly as returned (thinking blocks included) and never edited.

## Retrieval pipeline

### Ingestion (background)

```mermaid
flowchart LR
    SRC[Sources<br/>help center URLs · PDFs · Markdown] --> FETCH[Fetch / upload]
    FETCH --> PARSE[Parse to clean text<br/>keep headings]
    PARSE --> CHUNK[Chunk by heading<br/>~200–500 tokens]
    CHUNK --> EMB[Embed each chunk]
    EMB --> STORE[(kb_chunks<br/>text · tsvector · embedding)]
```

- **Chunk by heading, not by fixed size.** Help articles are already organised by question. A chunk = one heading's section, split further only if it is long. This keeps citations meaningful ("Returns > Return window").
- **Keep paragraphs as separate blocks.** At query time each paragraph becomes one text block inside a `search_result`, so a citation points at the exact paragraph.
- **Store both** a `tsvector` (keyword search) and an embedding (vector search) per chunk.
- **Re-sync** sources on a schedule; re-embed only chunks whose text hash changed.

### Query (per search tool call)

1. Run **keyword search** (PostgreSQL full-text, BM25-like ranking) and **vector search** (pgvector cosine) in parallel, top 20 each.
2. **Merge** with reciprocal rank fusion (RRF).
3. Optionally **re-rank** the top 20 with a re-ranking model and keep the top 3–5.
4. Return them to Claude as `search_result` blocks with `citations: {enabled: true}`.

| Why hybrid? | Example |
|---|---|
| Keywords catch exact terms | "ACM-10234", "COD", a product name |
| Vectors catch paraphrases | "my parcel hasn't come" → *Lost or late parcels* |

The MVP uses BM25 only, to run with zero extra services.

## Technology choices

| Need | Choice | Why | Alternatives |
|---|---|---|---|
| API and agent service | Python + FastAPI | Async, typed, fast to build; best LLM SDK support | Node.js + Fastify |
| LLM | Claude (default `claude-opus-5-5`) | Strong tool use, native citations for search results, server-side refusal fallbacks | Cheaper Claude models for high volume after evals pass ([07-cost.md](07-cost.md)) |
| Database | PostgreSQL + pgvector | One database for app data, full-text and vectors; row-level security for tenants | Separate vector DB (more moving parts) |
| Queue / cache | Redis | Sessions, rate limits, background jobs | SQS on AWS |
| Embeddings | A hosted embedding model or an open-source one (e.g. BGE, E5) | Pick by language coverage: test on your Urdu / Roman Urdu content | — |
| Frontend | Next.js | Inbox + dashboard; good auth libraries | Any SPA framework |
| Widget | Plain TypeScript, no framework | Small bundle that loads fast on customer sites | Preact |
| Observability | OpenTelemetry → your tracing backend | Trace each turn: model calls, tool calls, latency, tokens | Vendor APM |

## Channels

| Channel | Inbound | Outbound | Notes |
|---|---|---|---|
| Web widget | HTTPS POST + SSE stream | Same stream | Customer identity: anonymous, or a signed token from the store's login |
| Email | Provider webhook (parsed email) | Provider send API | Thread by `Message-ID` / `In-Reply-To`. Replies are not streamed |
| WhatsApp | Provider webhook | Provider send API | 24-hour customer service window rules apply; templates needed outside it |

The agent loop does not know which channel it is on, except for a short channel hint in the prompt (e.g. "WhatsApp: keep replies under 3 sentences, no links unless asked").

## Scaling notes

- **The agent service is stateless:** scale horizontally behind a load balancer.
- **Most latency is model time.** Stream replies so customers see text within a second or two; keep tool calls fast (cache order lookups for a few seconds).
- **Prompt caching:** system prompt and tools are identical across a tenant's conversations, and history grows append-only, so most input tokens are cache reads ([07-cost.md](07-cost.md)).
- **Ingestion is bursty:** run it on separate workers so a big upload never slows down live chats.
- **Rate limits:** per tenant and per customer (Redis), so one noisy tenant can't use up the shared API quota.
