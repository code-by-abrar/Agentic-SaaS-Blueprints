# 6. Deployment

> The workload is light: short API requests, one LLM call per analysis, and an hourly reminder job. A single small server runs the product for the first thousand users. Move to managed services when you need zero-downtime deploys and someone else to run the database.

## Option A: one server with Docker Compose

Good for a pilot, a final year project, or the first paying users.

```mermaid
flowchart LR
    U[Browser and extension] -->|HTTPS| CD[Caddy<br/>TLS, rate limit]
    CD --> API[api<br/>FastAPI]
    API --> PG[(postgres)]
    API --> RD[(redis<br/>queue)]
    RD --> WK[worker<br/>analyses]
    SC[scheduler<br/>hourly] --> PG
    WK --> PG
    WK --> CL[Claude API]
    API --> CL
    SC --> EM[Email provider]
    PG --> BK[Nightly backup<br/>to object storage]
```

| Part | Size | Notes |
|---|---|---|
| Server | 2 vCPU, 4 GB RAM, ~$12–24/month | Analyses wait on the network, not the CPU. Two workers handle bursts |
| PostgreSQL | Same server, a Docker volume | Nightly `pg_dump` to object storage; test a restore once |
| Redis | Same server | The job queue. If it is lost, queued jobs are marked failed and can be retried |
| Scheduler | A small container running the reminder job every hour | Idempotent: `notified_at` is set in the same transaction as the send |
| Caddy | Reverse proxy | Automatic HTTPS, request size limit, a basic rate limit per IP |

```yaml
# docker-compose.prod.yml (sketch)
services:
  api:
    image: ghcr.io/your-org/freelancer-assistant:${VERSION}
    command: uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000
    env_file: .env.production
    depends_on: [postgres, redis]
  worker:
    image: ghcr.io/your-org/freelancer-assistant:${VERSION}
    command: python -m app.worker          # pulls analyses from the queue
    env_file: .env.production
    deploy:
      replicas: 2
  scheduler:
    image: ghcr.io/your-org/freelancer-assistant:${VERSION}
    command: python -m app.scheduler       # reminders, digests, retention, every hour
    env_file: .env.production
  postgres:
    image: postgres:17
    volumes: [pgdata:/var/lib/postgresql/data]
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/pg_password
  redis:
    image: redis:7
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: [./Caddyfile:/etc/caddy/Caddyfile, caddy_data:/data]
volumes:
  pgdata:
  caddy_data:
```

Only Caddy publishes ports. The API, database and Redis are reachable only inside the Compose network.

## Option B: AWS

When you need managed backups, zero-downtime deploys and room to grow.

```mermaid
flowchart TB
    U[Users] --> CF[CloudFront<br/>web app]
    U --> ALB[Load balancer]
    ALB --> ECS[ECS Fargate<br/>api service]
    ECS --> SQS[SQS<br/>analysis queue]
    SQS --> WK[ECS Fargate<br/>worker service]
    EB[EventBridge Scheduler<br/>hourly] --> JOB[ECS task<br/>reminders and retention]
    ECS --> RDS[(RDS PostgreSQL)]
    WK --> RDS
    JOB --> RDS
    JOB --> SES[SES email]
    WK --> CL[Claude API]
    ECS --> CL
    SM[Secrets Manager<br/>API keys] -.-> ECS
    SM -.-> WK
```

| Service | Why |
|---|---|
| ECS Fargate (api, worker) | Containers without managing servers; scale the worker on queue depth |
| SQS | Retries with backoff and a dead-letter queue; a crashed worker's message becomes visible again |
| EventBridge Scheduler | The hourly reminder and retention jobs, with no always-on scheduler |
| RDS PostgreSQL | Managed backups, point-in-time restore, row-level security |
| SES | Reminder and digest emails |
| Secrets Manager | The Claude API key and database password, never in the image |
| CloudWatch | Logs, plus alarms on failed analyses, refusals and daily LLM spend |

The browser extension is published through the browser's extension store and only talks to your API. Ask for the narrowest permission: reading the active tab when the user clicks the button, not every page they visit.

## CI/CD

| Stage | What runs | Notes |
|---|---|---|
| Every push | `pytest` (offline, scripted responses and the SDK contract tests), lint, type check | No API key, no cost |
| Main branch | Build and push the image, deploy to staging, run migrations | Same image for staging and production |
| Prompt or schema change | The eval set against the live API ([09-risks-evals.md](09-risks-evals.md#running-evals)) | Manual trigger: it costs money. Record the scores with the prompt version |
| Release | Deploy to production; watch failed analyses and cost per analysis for an hour | Roll back by deploying the previous image tag |

## Configuration per environment

| Setting | Local (MVP) | Staging | Production |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | `.env` | Secrets Manager, separate key with a low spend limit | Secrets Manager, own key and workspace |
| `FREELANCE_MODEL` | `claude-opus-5-5` | Same as production | `claude-opus-5-5` (full analysis); a cheaper model for triage |
| `FREELANCE_EFFORT` / `FREELANCE_FOLLOW_UP_EFFORT` | `medium` / `low` | Same | Same, changed only after an eval run |
| `FREELANCE_FOLLOW_UP_DAYS` | `3,7` | `3,7` | `3,7`; users can change theirs |
| Database | SQLite file | RDS, small instance | RDS, Multi-AZ |
| Data retention | Manual delete | 7 days | 90 days for closed jobs |
| Email | None | Sandbox, team addresses only | SES production |

## Going live checklist

- [ ] Sign-in for every endpoint; job, profile and reminder access checked per user (and row-level security)
- [ ] Per-user plan limits and a global cap on concurrent Claude calls
- [ ] Rate limit on job creation per user and per IP
- [ ] Claude API key in a secret store; a monthly spend limit set in the Claude Console
- [ ] HTTPS only; secure cookies; CORS limited to your web app and extension
- [ ] Backups tested by a restore
- [ ] Retention job running and tested on staging data
- [ ] Terms of service say clearly that the product never applies or messages for the user, and that scam checks can miss things
- [ ] Each supported platform's terms read for what a third-party tool may do; the extension only reads a page when the user clicks
- [ ] Privacy policy covers job posts (they can contain client details) and how long they are kept
- [ ] Eval set passes on the production model and prompt version
- [ ] Alarms: failed analyses over 5%, refusals spike, daily LLM spend over budget, scheduler not run in 2 hours
- [ ] The "Not production-ready" warning removed only after all of the above
