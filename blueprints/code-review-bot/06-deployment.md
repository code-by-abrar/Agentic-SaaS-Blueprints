# 6. Deployment

Three ways to run it, from no servers at all to a full SaaS.

| Option | Infra | Good for |
|---|---|---|
| **0. GitHub Actions only** | None: the CLI runs inside your CI | One team, your own repositories, no product to sell |
| **A. One server with Docker Compose** | One VPS | A pilot SaaS, the first few organizations |
| **B. AWS** | Managed services | Paying customers, availability requirements |

## Option 0: GitHub Actions only

The MVP's CLI reads a diff and exits with code `1` when it finds a comment at or above `--fail-on`. That is enough for a CI check:

```yaml
# .github/workflows/ai-review.yml (sketch)
name: AI review
on:
  pull_request:          # NOT pull_request_target, see below

permissions:
  contents: read

jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v6
        with:
          python-version: "3.12"
      - run: pip install -r tools/review-bot/requirements.txt   # a copy of the MVP in your repo
      - name: Review the pull request diff
        working-directory: tools/review-bot
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          # Untrusted values go through env variables, never straight into the script.
          PR_TITLE: ${{ github.event.pull_request.title }}
          BASE_REF: ${{ github.base_ref }}
        run: |
          set -o pipefail
          git -C "$GITHUB_WORKSPACE" diff "origin/$BASE_REF...HEAD" \
            | python -m app.cli - --title "$PR_TITLE" --fail-on high \
            | tee "$GITHUB_STEP_SUMMARY"
```

Notes:

- The review appears in the job summary, and the check fails on `high` comments. Posting line comments needs a step that calls the reviews API with the job's `GITHUB_TOKEN` and `pull-requests: write` permission.
- **Use `pull_request`, not `pull_request_target`.** Workflows triggered by `pull_request` from a fork don't get your secrets, which is what you want. `pull_request_target` runs with your secrets in the base repository's context; combined with a checkout of the pull request's code, an outsider could get code to run with your API key.
- The PR title and branch name are written by the PR author. Writing `${{ github.event.pull_request.title }}` straight into `run:` would let a crafted title run shell commands, so the sketch passes them through `env:` and quotes them.
- `set -o pipefail` makes the step fail when the CLI exits with `1`, even though its output goes through `tee`.
- Cost control is your CI concurrency settings plus `CR_MAX_DIFF_CHARS`.

## Option A: one server with Docker Compose

A GitHub App needs a public HTTPS URL for webhooks, so the smallest SaaS setup is one VPS (2 vCPU, 4 GB RAM) with a reverse proxy that gets certificates automatically.

```yaml
# docker-compose.prod.yml (sketch)
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile", "caddy-data:/data"]
    depends_on: [api]

  api:
    image: ghcr.io/your-org/review-bot:1.0.0
    command: uvicorn app.web:create_app --factory --host 0.0.0.0 --port 8000
    env_file: .env.production
    depends_on: [postgres, redis]

  worker:
    image: ghcr.io/your-org/review-bot:1.0.0
    command: python -m app.worker
    env_file: .env.production
    deploy:
      replicas: 2
    depends_on: [postgres, redis]

  postgres:
    image: postgres:17
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/pg_password
    secrets: [pg_password]
    volumes: ["pg-data:/var/lib/postgresql/data"]

  redis:
    image: redis:7
    command: redis-server --appendonly yes
    volumes: ["redis-data:/data"]

secrets:
  pg_password:
    file: ./secrets/pg_password

volumes: { caddy-data: {}, pg-data: {}, redis-data: {} }
```

```text
# Caddyfile
review.example.com {
    reverse_proxy api:8000
}
```

- Only Caddy publishes ports. Postgres and Redis are reachable only inside the Compose network.
- Secrets: the App's private key, webhook secret and Anthropic key live in files readable only by the service user (or in a secret manager), never in the image.
- Back up Postgres nightly to object storage and test a restore once.
- Two workers are plenty to start; add more when the queue wait time grows.

## Option B: AWS

```mermaid
flowchart LR
    GH[GitHub webhooks] --> ALB[Application Load Balancer<br/>+ AWS WAF]
    ALB --> API[ECS Fargate<br/>api service]
    API --> SQS[(SQS queue<br/>+ dead-letter queue)]
    SQS --> WK[ECS Fargate<br/>worker service<br/>autoscaled on queue depth]
    WK --> RDS[(RDS PostgreSQL)]
    API --> RDS
    WK --> SM[Secrets Manager<br/>App key · webhook secret · Anthropic key]
    WK --> CL[Claude API]
    WK --> GHAPI[GitHub API]
    WK --> CW[CloudWatch<br/>logs · metrics · alarms]
```

| Piece | Choice | Why |
|---|---|---|
| Webhook endpoint | ALB → Fargate `api` service | Small, always on; WAF rate limits junk traffic |
| Queue | SQS with a dead-letter queue | Retries with visibility timeout; failed jobs land in the DLQ instead of looping |
| Workers | Fargate `worker` service, scaled on queue depth | Review time is mostly waiting on APIs; scale on backlog, not CPU |
| Database | RDS PostgreSQL (Multi-AZ when you have paying customers) | Managed backups and failover |
| Secrets | Secrets Manager | Rotation; workers read them at start |
| Outbound | NAT gateway (or VPC endpoints where they exist) | Workers call GitHub and the Claude API |

Set the SQS visibility timeout longer than your slowest review (for example 15 minutes), or a slow review will be picked up twice.

## CI/CD for the service itself

1. On every pull request: lint, unit tests (offline, with recorded model responses), contract tests with the real SDK and a stubbed transport, and the eval suite on a small sample when prompts or models change ([09-risks-evals.md](09-risks-evals.md)).
2. On merge to `main`: build one image, tag it with the commit SHA, push it.
3. Deploy the same image to staging, connected to a **staging GitHub App** installed on test repositories. Open a test pull request automatically and check the review appears.
4. Promote the image to production.

## Configuration per environment

| Setting | Development | Staging | Production |
|---|---|---|---|
| GitHub App | your own test App | staging App on test repositories | production App |
| Model / effort | default, or a cheaper model for UI work | same as production | per repository settings |
| Max diff size | small | production value | production value |
| Prompt and response logging | on | on, 7-day retention | off by default (opt-in debug per repository) |
| Error tracking | local | on | on, with source code and secrets scrubbed |

## Going live checklist

- [ ] Webhook signature verified on the raw body; unsigned requests rejected
- [ ] Duplicate deliveries ignored (delivery ID), one review per head commit (unique key)
- [ ] App permissions are the minimum: pull requests read/write, checks read/write, contents read, metadata read
- [ ] The bot never sends `APPROVE`; a test checks this
- [ ] Secrets redacted before any model call; secret values never stored or logged
- [ ] Diffs and file contents not stored beyond the short cache
- [ ] Per-organization concurrency limits on the queue; maximum diff size enforced
- [ ] Failed reviews end with a "review failed" status check, not silence
- [ ] Uninstall deletes the installation's data after the promised period
- [ ] Alerts on queue wait time, failure rate, refusal rate and daily cost per organization
- [ ] Privacy policy states which code goes to which model provider, and for how long
