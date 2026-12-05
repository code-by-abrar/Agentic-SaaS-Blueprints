# 6. Deployment

## Option A: one server with Docker Compose

Good for a pilot with a few dozen shops. Cheap enough to run on a small VPS.

```mermaid
flowchart LR
    U[Shopkeepers<br/>PWA + WhatsApp] -->|HTTPS| C[Caddy<br/>TLS, rate limits]
    P[WhatsApp provider] -->|webhook| C
    subgraph VPS [VPS 2 vCPU / 4 GB]
        C --> API[api<br/>FastAPI]
        API --> R[(Redis<br/>queue)]
        R --> W[worker<br/>agent + STT client]
        API --> PG[(PostgreSQL)]
        W --> PG
        CRON[scheduler<br/>daily summary, reminders] --> PG
    end
    W -->|Claude API, STT API| EXT[External APIs]
    PG -->|nightly encrypted dump| B[(Off-site backup)]
```

```yaml
# docker-compose.yml (sketch)
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: [./Caddyfile:/etc/caddy/Caddyfile, caddy-data:/data]
  api:
    build: .
    command: uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000
    env_file: .env
    depends_on: [postgres, redis]
  worker:
    build: .
    command: python -m app.worker
    env_file: .env
    depends_on: [postgres, redis]
  scheduler:
    build: .
    command: python -m app.scheduler
    env_file: .env
  postgres:
    image: postgres:17
    volumes: [pg-data:/var/lib/postgresql/data]
    environment: { POSTGRES_PASSWORD_FILE: /run/secrets/pg_password }
  redis:
    image: redis:7
volumes: { caddy-data: {}, pg-data: {} }
```

Only Caddy is published to the internet. Postgres and Redis stay on the internal Docker network.

### Backups matter more than usual

This app holds people's money records. Losing a ledger is worse than downtime.

- Nightly `pg_dump`, encrypted, copied off the server (object storage in another region).
- Keep 30 daily and 12 monthly copies.
- **Test a restore every month.** An untested backup is a hope, not a backup.
- Let shops export their own ledger (PDF/Excel) any time, so they never depend on you alone.

## Option B: cloud

For hundreds of shops and higher availability.

```mermaid
flowchart LR
    U[PWA + WhatsApp] --> LB[Load balancer + WAF]
    LB --> API[API service<br/>2+ containers]
    API --> Q[Managed queue]
    Q --> W[Worker service<br/>autoscaled]
    API --> DB[(Managed PostgreSQL<br/>multi-AZ, PITR)]
    W --> DB
    W --> S3[(Object storage<br/>voice notes, exports)]
    SCH[Scheduled jobs] --> DB
    W --> EXT[Claude API · STT · WhatsApp provider]
```

| Piece | Example (AWS) | Notes |
|---|---|---|
| Containers | ECS Fargate | API and worker as separate services |
| Database | RDS PostgreSQL, Multi-AZ, point-in-time recovery | The one thing you must not lose |
| Queue | SQS FIFO with message group = `shop_id` | Keeps each shop's messages in order |
| Files | S3 with a lifecycle rule (delete audio after 30 days) | |
| Secrets | Secrets Manager | Claude API key, WhatsApp tokens, DB password |
| Region | Closest to your users with the services you need | Check data residency rules for financial-ish records in your country |

## CI/CD

```mermaid
flowchart LR
    PR[Pull request] --> T[Unit tests<br/>ledger rules, tools]
    T --> E[Offline agent tests<br/>fake client]
    E --> M[Merge to main]
    M --> B[Build image]
    B --> EV[Eval run on staging<br/>real model, real-message set]
    EV -->|scores ≥ last release| D[Deploy]
```

The eval run (see [09-risks-evals.md](09-risks-evals.md)) is the gate for any prompt, tool or model change. A drop in "correct amount" or "correct direction" blocks the release.

## Configuration per environment

| Setting | Local | Staging | Production |
|---|---|---|---|
| `LEDGER_MODEL` | `claude-opus-5-5` | as production | chosen by evals |
| `LEDGER_CONFIRM_ABOVE` | 10,000 | 10,000 | per shop, from settings |
| WhatsApp | off (web chat only) | provider sandbox | live number |
| Reminders | drafts only | sandbox numbers only | approved templates, opt-in only |
| Data | seed file | synthetic shops | real shops |

## Going live checklist

- [ ] Phone-number login with OTP; owner and staff roles
- [ ] Row-level security per shop, with a test that proves isolation
- [ ] Encrypted off-site backups, and a restore you have actually tested
- [ ] WhatsApp signature verification and idempotent webhook handling
- [ ] Reminder opt-in recorded per customer; approved templates only
- [ ] Spending limit and alerts on the Claude API account; per-shop daily message cap
- [ ] Eval suite passing on real (consented, anonymised) shopkeeper messages
- [ ] Clear terms: this is a record-keeping tool, not accounting or legal advice
- [ ] The rest of the [security checklist](../../SECURITY.md#before-you-build-a-real-product-from-a-blueprint)
