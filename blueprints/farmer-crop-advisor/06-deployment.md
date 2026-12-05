# 6. Deployment

## Option A: one server with Docker Compose

For a pilot with one partner organisation (a few thousand farmers).

```mermaid
flowchart LR
    WA[WhatsApp provider] --> C[Caddy<br/>TLS]
    EX[Experts' browsers] --> C
    C --> API[api<br/>FastAPI]
    API --> R[(Redis<br/>queue)]
    R --> W[worker<br/>media + agent]
    API --> PG[(PostgreSQL)]
    W --> PG
    W --> S3[(Object storage<br/>photos)]
    API --> S3
    PG -. nightly .-> B[(Off-site backups)]
```

| Piece | Sizing |
|---|---|
| VPS | 2–4 vCPU, 4–8 GB RAM. Image resizing is the only CPU-heavy work, and it is fast at ~1,500 px |
| Object storage | S3-compatible bucket, private, with lifecycle rules for photo retention |
| Speech-to-text | Hosted API to start; a GPU only if volume justifies self-hosting |

```yaml
# docker-compose.yml (sketch)
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
  api:
    build: .
    env_file: .env            # ANTHROPIC_API_KEY, DATABASE_URL, S3_*, WHATSAPP_*
    command: uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000
  worker:
    build: .
    env_file: .env
    command: python -m app.worker
  redis:
    image: redis:7
  postgres:
    image: postgres:17
    volumes: ["pgdata:/var/lib/postgresql/data"]
volumes:
  pgdata:
```

Only Caddy is published to the internet. The MVP's own `docker-compose.yml` binds to `127.0.0.1` because it has no login.

### Things that differ from a text-only agent

- **Upload size.** Set a body size limit at the proxy (photos after browser resizing are a few hundred KB; reject anything over ~10 MB).
- **Photos never on local disk** in production: the worker streams them to object storage after cleaning.
- **Signed URLs** for the expert console, valid for minutes.
- **Backups** cover PostgreSQL; object storage uses versioning plus lifecycle deletion. Test restoring both.

## Option B: cloud

For several organisations and provinces.

| Need | Example (AWS names; other clouds have equivalents) |
|---|---|
| API and workers | Containers (ECS Fargate or similar), autoscaling workers on queue depth |
| Queue | SQS |
| Database | Managed PostgreSQL, Multi-AZ, encrypted |
| Photos | S3, private, SSE encryption, lifecycle rules |
| Secrets | Secrets Manager |
| Expert console | Static site on a CDN + the API |
| Monitoring | Logs, metrics, alerts on queue age and expert backlog |

Scale workers on **queue age**, not CPU: the slow part is the model call.

## CI/CD

```mermaid
flowchart LR
    PR[Pull request] --> T[Unit tests<br/>offline, no key]
    T --> G{Guide or prompt<br/>changed?}
    G -->|yes| E[Photo eval set<br/>real model, nightly or on demand]
    G -->|no| B[Build image]
    E --> B
    B --> S[Staging]
    S --> P[Production]
```

- Unit tests run on every PR without an API key (as in this repo's `mvp-tests.yml`).
- **Any change to the prompt, the tools, the advice rules, the model or the guide runs the photo eval set** ([09-risks-evals.md](09-risks-evals.md)) and needs sign-off from an agronomist if safety metrics move.
- Guide changes go through their own review (two people), and are deployed as a new guide version, not as code.

## Configuration per environment

| Setting | Dev | Staging | Production |
|---|---|---|---|
| `ADVISOR_MODEL` | Cheaper model is fine | Same as production | The model the evals approved |
| `ADVISOR_CHEMICAL_MIN_CONFIDENCE` | `high` | `high` | `high` unless evals and experts agree otherwise |
| Guide | Sample | Latest draft | Latest published version |
| WhatsApp | Sandbox number | Test number | Real number, approved templates |
| Photo retention | 1 day | 7 days | Per policy (e.g. 90 days) |

## Going live checklist

- [ ] Guide written and signed off by plant protection experts for the target crops, region and season
- [ ] Banned and restricted products checked against current local rules
- [ ] Experts on the roster for the season, with response-time targets and a backup
- [ ] Photo eval set passed, with the unsafe-advice rate reviewed by an agronomist
- [ ] Clear disclaimer in the first message, in the farmer's language
- [ ] Consent flow for storing photos, and a deletion path
- [ ] Rate limits per phone number; spending limit on the Claude API account
- [ ] Authentication on every expert and partner endpoint; audit log on
- [ ] Backups tested, including photo storage
- [ ] A plan for outbreaks: templates for many identical answers, extra experts
