# 6. Deployment

Two options: a cheap single server to start, and an AWS setup for when you have paying customers. Whichever you choose, go through the checklist in [SECURITY.md](../../SECURITY.md) first; the MVP itself must not be exposed to the internet.

## Option A: one server with Docker Compose

Good for a pilot with one to a few tenants. A 2 vCPU / 4 GB VPS is enough to start.

```mermaid
flowchart LR
    U[Internet] --> CD[Caddy<br/>TLS + reverse proxy]
    subgraph VPS["One VPS (Docker Compose)"]
        CD --> API[api<br/>FastAPI]
        CD --> WEB[web<br/>Next.js inbox + dashboard]
        API --> PG[(postgres + pgvector)]
        API --> RD[(redis)]
        WK[worker<br/>ingestion · webhooks · summaries] --> PG
        WK --> RD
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
    image: ghcr.io/your-org/support-api:1.4.0
    env_file: .env.production        # secrets injected at deploy time, never committed
    depends_on: [postgres, redis]

  worker:
    image: ghcr.io/your-org/support-api:1.4.0
    command: ["python", "-m", "app.worker"]
    env_file: .env.production
    depends_on: [postgres, redis]

  web:
    image: ghcr.io/your-org/support-web:1.4.0

  postgres:
    image: pgvector/pgvector:pg17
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

- Caddy gets TLS certificates automatically.
- Only Caddy publishes ports; Postgres and Redis stay on the internal Docker network.
- Back up with a nightly `pg_dump` to object storage, and **test a restore** once a month.
- Pin image versions (no `latest`) so a restart never pulls surprise changes.

## Option B: AWS

```mermaid
flowchart TB
    U[Customers and staff] --> R53[Route 53]
    R53 --> CF[CloudFront<br/>widget JS · dashboard · WAF]
    subgraph VPC["VPC"]
        subgraph PUB["Public subnets"]
            ALB[Application Load Balancer]
            NAT[NAT gateway]
        end
        subgraph PRIV["Private subnets"]
            API[ECS Fargate: api]
            WK[ECS Fargate: workers]
            RDS[(RDS PostgreSQL<br/>+ pgvector, Multi-AZ)]
            EC[(ElastiCache Redis)]
        end
    end
    subgraph AWS["AWS managed services"]
        SQS[(SQS queues)]
        S3[(S3: uploads, backups)]
        SM[Secrets Manager]
        CW[CloudWatch / OpenTelemetry]
    end
    CF --> ALB --> API
    API --> RDS
    API --> EC
    API --> SQS --> WK
    WK --> RDS
    WK --> S3
    API & WK --> NAT --> CL[Claude API]
    SM -. secrets .-> API & WK
    API & WK -. logs and traces .-> CW
```

| Piece | Service | Notes |
|---|---|---|
| Widget, dashboard | S3 + CloudFront | Static assets; AWS WAF rules on CloudFront for abuse |
| API | ECS Fargate behind an ALB | 2+ tasks across availability zones; scale on CPU and request count |
| Workers | ECS Fargate reading SQS | Ingestion, webhook processing, summaries; scale on queue depth |
| Database | RDS for PostgreSQL with `pgvector` | Multi-AZ for production; automated backups with point-in-time recovery |
| Cache / rate limits | ElastiCache for Redis | |
| Files | S3 | Uploaded docs, attachments; bucket not public |
| Secrets | Secrets Manager | Claude API key, store credentials, DB password; rotated |
| Observability | CloudWatch + OpenTelemetry traces | Trace every turn: model calls, tool calls, tokens, latency |

## CI/CD

```mermaid
flowchart LR
    PR[Pull request] --> T[Tests + lint<br/>+ offline evals]
    T --> M[Merge to main]
    M --> B[Build images<br/>tag = git SHA]
    B --> S[Deploy to staging<br/>run migrations]
    S --> E[Eval suite on staging<br/>real API, small set]
    E -->|pass| P[Deploy to production<br/>rolling / blue-green]
```

- **Migrations** (for example with Alembic) run as a one-off task before the new version starts. Write them to be backward compatible, so old and new versions can run side by side during a rolling deploy.
- **Prompt and tool changes are code changes.** They go through review and the eval suite like any other change ([09-risks-evals.md](09-risks-evals.md)).
- Keep **staging** on the same model and settings as production, with fake store data.

## Configuration per environment

| Setting | Development | Staging | Production |
|---|---|---|---|
| Model | `claude-opus-5-5` | Same as prod | `claude-opus-5-5` (or per-route models after evals) |
| Data | Seed data | Fake tenants and stores | Real |
| Claude API key | Personal dev key with a low spend limit | Staging key | Production key, spend limit and alerts |
| Logs | Full | Full, PII redacted | PII redacted |
| Debug endpoints | On | Off | Off |

## Going live checklist

- [ ] Every item in [SECURITY.md → Before you build a real product](../../SECURITY.md#before-you-build-a-real-product-from-a-blueprint)
- [ ] Spend limit and usage alerts on the Claude API account
- [ ] Backups automated **and** a restore tested
- [ ] Alerts: error rate, p95 reply latency, handoff rate spike, queue depth
- [ ] Fallback when the AI is unavailable: the widget offers "leave a message" and creates a ticket
- [ ] Status page or banner for incidents
- [ ] Load test: expected peak conversations per minute, with mocked model latency
