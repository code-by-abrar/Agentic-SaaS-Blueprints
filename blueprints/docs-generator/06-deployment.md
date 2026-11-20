# 6. Deployment

> The MVP is for your own machine only: it has no login, so anyone who can reach it can read the repositories you uploaded and spend your API credits. Its compose file binds to `127.0.0.1` for that reason. The options below are for the full product.

## Option A: one server with Docker Compose

Good for a pilot with up to a few hundred developers. One VPS (2 vCPU, 4 GB RAM, about $12–24 a month) runs everything.

```yaml
# docker-compose.prod.yml (sketch)
services:
  api:
    image: ghcr.io/you/docs-generator-api:1.4.0
    env_file: .env.production
    depends_on: [db, redis]
    expose: ["8000"]
  worker:
    image: ghcr.io/you/docs-generator-api:1.4.0
    command: ["python", "-m", "app.worker"]
    env_file: .env.production
    depends_on: [db, redis]
    deploy:
      replicas: 2          # each worker runs one repository at a time
  db:
    image: postgres:17
    volumes: ["pgdata:/var/lib/postgresql/data"]
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/db_password
    secrets: [db_password]
  redis:
    image: redis:7
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile", "caddy-data:/data"]
volumes:
  pgdata:
  caddy-data:
secrets:
  db_password:
    file: ./secrets/db_password
```

- **Snapshots** go to an S3-compatible bucket (Cloudflare R2, Backblaze B2 or MinIO on the same server) with a 30-day expiry rule, not to the database volume.
- **The GitHub App private key** and the Anthropic API key are files mounted as secrets, readable only by the app user, never baked into the image.
- **Backups:** a nightly `pg_dump` to the bucket. Snapshots are not backed up on purpose: they expire anyway, and the repository is the source of truth.
- **Caddy** terminates TLS and is the only service with public ports. The GitHub webhook endpoint is `https://docs.example.com/v1/github/webhook`.

## Option B: AWS

```mermaid
flowchart LR
    U[Developers] --> CF[CloudFront<br/>web app]
    U --> ALB[Load balancer]
    GH[GitHub webhooks] --> ALB
    ALB --> API[ECS Fargate<br/>API service]
    API --> SQS[SQS queue]
    SQS --> W[ECS Fargate<br/>workers]
    W --> S3[(S3<br/>snapshots, 30-day rule)]
    API --> RDS[(RDS PostgreSQL)]
    W --> RDS
    W --> CL[Claude API]
    W --> GHAPI[GitHub API]
    SM[Secrets Manager] --> API
    SM --> W
```

| Piece | Choice | Notes |
|---|---|---|
| Web app | Next.js on S3 and CloudFront, or Vercel | Static build plus API calls |
| API | ECS Fargate, 2 tasks of 0.5 vCPU / 1 GB | Behind an Application Load Balancer |
| Workers | ECS Fargate, scaled on SQS queue depth (0 to N tasks) | Network bound: a run waits on Claude for minutes, so many small tasks are better than a few big ones |
| Queue | SQS with a dead-letter queue | Visibility timeout longer than the longest run (10 minutes) |
| Database | RDS PostgreSQL, `db.t4g.small`, Multi-AZ when paying customers depend on it | Row-level security per organization |
| Snapshots | S3, SSE-KMS encryption, lifecycle rule: delete after 30 days, block public access | Prefix per organization; the worker role can only read and write `snapshots/` |
| Secrets | Secrets Manager: Anthropic key, GitHub App private key and webhook secret, database password | Rotated; never in environment files in the image |
| Docs preview | A separate Fargate task with no network access runs `mkdocs build`, then copies the site to an S3 preview bucket | The repository's own `mkdocs.yml` and plugins are never used; only the generated one |

## CI/CD

```yaml
# .github/workflows/deploy.yml (sketch)
on:
  push:
    branches: [main]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: {python-version: "3.12"}
      - run: pip install -r requirements-dev.txt
      - run: pytest
  deploy:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: docker build -t $IMAGE:${{ github.sha }} .
      - run: docker push $IMAGE:${{ github.sha }}
      - run: ./scripts/deploy.sh ${{ github.sha }}   # update the ECS services or the compose file
```

- Tests run offline with scripted model replies; they never need an API key.
- Run the eval set ([09-risks-evals.md](09-risks-evals.md)) before changing the model, the effort, the prompt or the schema, not on every push: it costs real money.
- Database migrations run as a one-off task before the new API version starts.

## Configuration per environment

| Setting | Development | Staging | Production |
|---|---|---|---|
| `DOCS_MODEL` | `claude-haiku-5-5` (cheap while building the UI) | `claude-opus-5-5` | `claude-opus-5-5` (or Sonnet 5.5 after an eval) |
| `DOCS_EFFORT` | `low` | `medium` | `medium` |
| `DOCS_MAX_CONTEXT_CHARS` | `60000` | `240000` | `240000` |
| `DOCS_MAX_UPLOAD_MB` | `20` | `20` | `20` |
| `DOCS_ALLOW_GITHUB` | `true` | `true` | `true` |
| GitHub App | A separate dev app on a test organization | A staging app | The public app |
| Snapshot retention | 1 day | 7 days | 30 days |
| Anthropic workspace | Dev workspace with a low spend limit | Staging workspace | Production workspace with a spend alert |

Use separate Anthropic workspaces per environment: spend limits and usage reports stay separate, and prompt caches are per workspace anyway.

## Going live checklist

- [ ] Login and organizations; every query scoped by organization, with row-level security as a second line
- [ ] Rate limits per user and per organization; plan limits on runs per month
- [ ] GitHub App permissions reviewed: contents read-only; pull requests only when PR mode is on; no workflow, admin or secrets permissions
- [ ] Webhook signatures checked on every request; replayed deliveries ignored (by delivery ID)
- [ ] Snapshots encrypted, prefixed per organization, deleted by a lifecycle rule, and deleted at once with the project
- [ ] Upload limits set (`DOCS_MAX_UPLOAD_MB`, `DOCS_MAX_FILES`, `DOCS_MAX_FILE_KB`, `DOCS_MAX_REPO_CHARS`) and tested with a zip bomb and a zip-slip archive
- [ ] Nothing from a repository is ever executed by the API or the workers; the docs preview build runs in a sandbox with no network
- [ ] Secret redaction tested with your own patterns; consider a dedicated scanner (gitleaks) before sending code to any third party
- [ ] A privacy policy that says what is sent to the Claude API, how long snapshots are kept, and that code is never used for training
- [ ] Spend alerts on the Anthropic workspace; LLM cost per active user per month on a dashboard
- [ ] The eval set passes on the production model and settings
- [ ] Alerts on failed runs, queue depth and webhook errors
