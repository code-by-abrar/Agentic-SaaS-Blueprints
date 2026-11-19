# 6. Deployment

Two options: one server that does everything (cheap, fine for a few teams), and a cloud setup where transcription runs on separate workers that scale with the queue.

## Option A: one server with Docker Compose

```mermaid
flowchart LR
    U[Users] -->|HTTPS| C[Caddy<br/>TLS, upload size limit]
    C --> API[API<br/>FastAPI]
    API --> PG[(PostgreSQL)]
    API --> R[(Redis queue)]
    R --> WS[Speech-to-text worker<br/>faster-whisper, CPU]
    R --> WN[Notes worker<br/>Claude API]
    WS & WN --> PG
    API & WS --> V[(Volume<br/>audio until transcribed,<br/>speech model)]
    WN -->|text only| CL[Claude API]
```

| Item | Suggestion | Why |
|---|---|---|
| Server | 4 to 8 vCPU, 8 to 16 GB RAM, 80 GB disk | Transcription uses every core; the `small` model needs about 1 GB of RAM, `medium` about 2.5 GB |
| Workers | 1 speech-to-text worker per server (it uses all cores), 2 notes workers | Two transcriptions at once on one CPU are each slower, not faster in total |
| Disk | Audio waiting to be transcribed, plus the speech model (0.5 to 3 GB) | Audio is deleted after transcription, so disk use stays flat |
| Backups | Nightly `pg_dump` to another provider, encrypted, kept 14 days | Audio isn't backed up: it's deleted anyway |

```yaml
# docker-compose.prod.yml (sketch)
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile", "caddy-data:/data"]
  api:
    build: .
    command: uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000
    env_file: .env
    depends_on: [postgres, redis]
  stt-worker:
    build: .
    command: python -m app.workers.transcribe
    env_file: .env
    volumes: ["audio:/app/state/uploads", "models:/app/state/models"]
    deploy:
      resources:
        limits: {cpus: "6"}   # leave cores for the API and database
  notes-worker:
    build: .
    command: python -m app.workers.notes
    env_file: .env
    deploy: {replicas: 2}
  postgres:
    image: postgres:17
    volumes: ["pg-data:/var/lib/postgresql/data"]
    env_file: .env.postgres
  redis:
    image: redis:7
volumes: {caddy-data: {}, pg-data: {}, audio: {}, models: {}}
```

How long transcription takes on a CPU, so you can size the server:

| Model | Roughly, per hour of audio, on 8 CPU threads | Measure on your server |
|---|---|---|
| `small`, int8 | 8 to 15 minutes | faster-whisper's own benchmark transcribes 13 minutes of audio with `small` (int8) in about 2 minutes on 8 threads |
| `medium`, int8 | 25 to 45 minutes | |
| `large-v3` | Too slow on a CPU for daily use | Use a GPU |

These are estimates. Speed depends on the CPU, the audio (silence is skipped) and the language. Time a real one-hour meeting before choosing a model.

## Option B: AWS

```mermaid
flowchart TB
    U[Users] --> CF[CloudFront + WAF]
    CF --> ALB[Load balancer]
    ALB --> ECS[API on ECS Fargate]
    U -->|pre-signed PUT| S3[(S3: audio<br/>SSE-KMS, lifecycle delete)]
    ECS --> RDS[(RDS PostgreSQL)]
    ECS --> SQS1[[SQS: transcribe]]
    S3 -.->|object created| SQS1
    SQS1 --> GPU[Speech-to-text workers<br/>ECS on GPU instances,<br/>scale on queue depth, min 0]
    GPU --> S3
    GPU --> RDS
    GPU --> SQS2[[SQS: write_notes]]
    SQS2 --> NW[Notes workers<br/>ECS Fargate]
    NW --> CL[Claude API]
    NW --> RDS
    SM[Secrets Manager] -.-> ECS & NW
```

| Piece | Setting | Why |
|---|---|---|
| S3 bucket for audio | Block public access, SSE-KMS, lifecycle rule deleting objects after 1 day as a safety net, no versioning | Workers delete audio right after transcription; the rule catches anything left behind |
| SQS queues | Visibility timeout longer than the longest transcription (for example 90 minutes), dead-letter queue after 3 attempts | A crashed worker's job comes back; a file that always crashes stops retrying |
| Speech-to-text workers | GPU instances in an auto scaling group, scaled on queue length, minimum 0 | GPUs are expensive when idle. Scaling to zero means the first meeting after a quiet hour waits for a worker to start (a few minutes) |
| Notes workers | Fargate, 2 tasks, back off on `429` | One API call per meeting; cheap |
| Database | RDS PostgreSQL, Multi-AZ, encrypted, automated backups | Row-level security per workspace |
| Secrets | Claude API key and database password in Secrets Manager | Never in images or environment files |
| Networking | Workers in private subnets; outbound access only to the Claude API and AWS services | Transcript text leaves only to the Claude API |

Workers can't reach the internet to download the speech model at start-up in this setup, so bake the model into the worker image (or put it in S3 and copy it at start).

## CI/CD

| Stage | What runs |
|---|---|
| Pull request | `pytest` (offline, recorded responses), linting, the SDK contract tests, Docker build |
| Main branch | Build and push images; deploy to staging |
| Staging | Run the eval set ([09-risks-evals.md](09-risks-evals.md)) on real models; block the release if action item precision or recall drops |
| Production | Rolling deploy. Workers finish their current job before stopping (the job returns to the queue if they are killed) |

Prompt and model changes go through the same pipeline as code: they change behaviour, so they need the eval run.

## Configuration per environment

| Setting | Local | Staging | Production |
|---|---|---|---|
| `MEETING_MODEL` | `claude-opus-5-5` | Same as production | `claude-opus-5-5` (or what evals chose) |
| `MEETING_WHISPER_MODEL` | `small` (or `tiny` for quick tests) | Same as production | `small` on CPU, `large-v3` on GPU |
| `MEETING_WHISPER_DEVICE` | `cpu` | `cuda` | `cuda` |
| `MEETING_KEEP_AUDIO` | `false` | `false` | Workspace setting, default `false` |
| Retention job | Off | Daily | Hourly |
| Data | Synthetic samples only | Synthetic and consented test meetings | Real meetings |

## Going live checklist

- [ ] Login, workspaces and per-meeting access; every endpoint checks access
- [ ] Consent text reviewed by someone who knows the recording laws where your users are; the bot announces itself
- [ ] Audio deleted after transcription, with the storage lifecycle rule as a safety net; retention job tested
- [ ] Encryption at rest (database, storage) and in transit
- [ ] Upload limits: size, type checked by content, hours per month per plan, rate limits
- [ ] Monthly spending limit and alerts on the Claude API account; cost per meeting logged
- [ ] Eval set passes on the production model and prompt
- [ ] A person must accept action items before anything is shared or synced
- [ ] Transcript text never rendered as HTML; webhooks carry no transcript text
- [ ] Data deletion and export tested end to end (a meeting, a user, a workspace)
- [ ] Logs don't contain transcript text or audio file names that could identify people
- [ ] Incident plan: who is told, and how, if meeting data leaks
