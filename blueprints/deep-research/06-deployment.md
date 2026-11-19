# 6. Deployment

Research jobs run for minutes, so the deployment is shaped around **workers and a queue**, not around fast web requests. Two options: one server to start, and a cloud setup when you have paying teams. Whichever you choose, go through the checklist in [SECURITY.md](../../SECURITY.md) first; the MVP itself must not be exposed to the internet.

## Option A: one server with Docker Compose

Good for a pilot with a few teams. A 2 vCPU / 4 GB VPS runs several jobs at once, because workers mostly wait on the Claude API.

```mermaid
flowchart LR
    U[Internet] --> CD[Caddy<br/>TLS + reverse proxy]
    subgraph VPS["One VPS (Docker Compose)"]
        CD --> API[api<br/>FastAPI: plans, job API, SSE]
        CD --> WEB[web<br/>Next.js]
        API --> PG[(postgres)]
        API --> RD[(redis<br/>queue + progress)]
        WK[worker × 2<br/>orchestrator + researchers + writer] --> PG
        WK --> RD
        WK --> FS[(local volume<br/>snapshots · transcripts)]
    end
    API --> CL[Claude API]
    WK --> CL
    PG -. nightly backup .-> OS[(Object storage)]
```

```yaml
# docker-compose.prod.yml (sketch)
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile", "caddy-data:/data"]

  api:
    image: ghcr.io/your-org/research-api:1.2.0
    command: ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
    env_file: .env.production        # secrets injected at deploy time, never committed
    depends_on: [postgres, redis]

  worker:
    image: ghcr.io/your-org/research-api:1.2.0
    command: ["python", "-m", "app.worker", "--concurrency", "2"]   # 2 jobs at once per container
    env_file: .env.production
    stop_grace_period: 10m           # let running jobs finish on deploy
    deploy: { replicas: 2 }
    depends_on: [postgres, redis]

  web:
    image: ghcr.io/your-org/research-web:1.2.0

  postgres:
    image: postgres:17
    volumes: ["pg-data:/var/lib/postgresql/data"]
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/pg_password
    secrets: [pg_password]

  redis:
    image: redis:7
    command: ["redis-server", "--appendonly", "yes"]

volumes: { caddy-data: {}, pg-data: {} }
secrets:
  pg_password: { file: ./secrets/pg_password }
```

- **Long jobs and deploys:** give workers a long `stop_grace_period` so a deploy doesn't kill a job halfway (and waste what was spent). Workers stop taking new jobs on `SIGTERM` and finish the current one.
- **Stuck jobs:** a periodic task fails jobs whose heartbeat is older than 5 minutes ([04-data-model.md](04-data-model.md#key-queries)). The MVP does the same on startup.
- **Proxy timeouts:** the SSE endpoint holds a connection open for minutes. Set the reverse proxy's read timeout above your longest job, or rely on the client reconnecting with `Last-Event-ID`.
- Only Caddy publishes ports; Postgres and Redis stay on the internal Docker network. Pin image versions.

## Option B: AWS

```mermaid
flowchart TB
    U[Users] --> CF[CloudFront<br/>web app · WAF]
    subgraph VPC["VPC"]
        subgraph PUB["Public subnets"]
            ALB[Application Load Balancer<br/>idle timeout raised for SSE]
            NAT[NAT gateway]
        end
        subgraph PRIV["Private subnets"]
            API[ECS Fargate: api]
            WK[ECS Fargate: workers<br/>scale on queue depth]
            RDS[(RDS PostgreSQL<br/>Multi-AZ)]
            EC[(ElastiCache Redis<br/>progress pub/sub)]
        end
    end
    SQS[(SQS: research jobs<br/>visibility timeout > longest job)]
    S3[(S3: snapshots · transcripts · exports)]
    SM[Secrets Manager]
    CF --> ALB --> API
    API --> RDS
    API --> SQS --> WK
    WK --> RDS
    WK --> EC
    API --> EC
    WK --> S3
    API & WK --> NAT --> CL[Claude API]
    SM -. secrets .-> API & WK
```

| Piece | Service | Notes |
|---|---|---|
| Web app | S3 + CloudFront | Static Next.js export, or a small Fargate service for server rendering |
| API | ECS Fargate behind an ALB | Raise the ALB idle timeout (e.g. 300 s) for SSE; clients reconnect after it |
| Workers | ECS Fargate reading SQS | Scale on queue depth and on "jobs running per task". SQS visibility timeout longer than the longest job, extended by the worker while it runs |
| Database | RDS for PostgreSQL | Multi-AZ; point-in-time recovery |
| Progress | ElastiCache for Redis | Pub/sub for live events; the job log in PostgreSQL is the source of truth |
| Files | S3 | Page snapshots, transcripts, exports; lifecycle rules delete transcripts after 30 days |
| Secrets | Secrets Manager | Claude API key, DB password, webhook signing keys |
| Observability | CloudWatch + OpenTelemetry | One trace per job, a span per model call and per tool use; tokens and cost as span attributes |

Workers make outbound calls only to the Claude API. The web searching happens on Anthropic's side, so you don't need egress to the open internet from your workers (unless you add your own fetch tool, such as PDF text extraction).

## CI/CD

```mermaid
flowchart LR
    PR[Pull request] --> T[Unit + contract tests<br/>offline, no API key]
    T --> M[Merge to main]
    M --> B[Build images<br/>tag = git SHA]
    B --> S[Deploy to staging]
    S --> E[Research eval set<br/>real API, 10–20 questions]
    E -->|scores hold| P[Deploy to production<br/>drain workers, then roll]
```

- **Offline tests on every pull request:** the MVP's tests use scripted model responses and run in seconds with no API key ([`mvp/tests/`](mvp/tests/)).
- **Real evals before production:** a small set of research questions with known good sources, scored for citation accuracy and coverage ([09-risks-evals.md](09-risks-evals.md)). This costs a few dollars per run; run it on prompt, model, effort or budget changes and nightly.
- **Draining:** stop sending new jobs to old workers, wait for running jobs (up to the grace period), then replace them.

## Configuration per environment

| Setting | Development | Staging | Production |
|---|---|---|---|
| Models | `claude-opus-5-5` | Same as prod | `claude-opus-5-5`, researchers possibly cheaper after evals |
| Budgets | Low (2 sub-questions, 3 searches) | Same as prod | Per team, from the database |
| Claude API key | Personal key with a low spend limit | Staging key | Production key, spend limit and alerts |
| Web search enabled in the Claude Console | Yes | Yes | Yes (an organization admin turns it on) |
| Transcripts kept | Forever (local) | 7 days | 30 days |
| Debug endpoints (transcripts) | On | Admin only | Admin only |

## Going live checklist

- [ ] Every item in [SECURITY.md → Before you build a real product](../../SECURITY.md#before-you-build-a-real-product-from-a-blueprint)
- [ ] Spend limit and usage alerts on the Claude API account; per-team budgets enforced before approval
- [ ] Jobs survive deploys (grace period) and crashes (heartbeat + stuck-job sweeper)
- [ ] Alerts: job failure rate, "no evidence" rate, evidence drop rate, p95 job duration, cost per job
- [ ] Backups automated **and** a restore tested
- [ ] Source rules and a takedown process (someone asks you to remove a stored snapshot of their page)
- [ ] Clear wording in the product that reports summarise web sources and can be wrong
