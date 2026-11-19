# 4. Data Model

PostgreSQL in production. The MVP uses SQLite with two of these tables (`reviews`, `review_comments`); see [MVP vs production](#mvp-vs-production).

## Entity relationships

```mermaid
erDiagram
    INSTALLATION ||--o{ REPOSITORY : has
    INSTALLATION ||--o{ MEMBER : has
    REPOSITORY ||--|| REPO_SETTINGS : has
    REPOSITORY ||--o{ SUPPRESSION_RULE : has
    REPOSITORY ||--o{ PULL_REQUEST : has
    PULL_REQUEST ||--o{ REVIEW_RUN : has
    REVIEW_RUN ||--o{ REVIEW_COMMENT : has
    REVIEW_COMMENT ||--o{ COMMENT_FEEDBACK : gets
    REVIEW_RUN ||--o{ MODEL_CALL : makes
    INSTALLATION ||--o{ WEBHOOK_DELIVERY : receives
```

An **installation** is one GitHub organization (or user) that installed the App. It is the tenant: every other row belongs to exactly one installation.

## Tables

### Installations and people

```sql
CREATE TABLE installations (
    id                  BIGINT PRIMARY KEY,          -- GitHub installation ID
    account_login       TEXT NOT NULL,               -- org or user name
    account_type        TEXT NOT NULL CHECK (account_type IN ('Organization', 'User')),
    plan                TEXT NOT NULL DEFAULT 'free',
    suspended_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE members (
    installation_id     BIGINT NOT NULL REFERENCES installations(id),
    github_user_id      BIGINT NOT NULL,
    login               TEXT NOT NULL,
    role                TEXT NOT NULL CHECK (role IN ('viewer', 'admin')),
    PRIMARY KEY (installation_id, github_user_id)
);
```

No passwords: people sign in with GitHub, and the role comes from the installation's admins.

### Repositories and settings

```sql
CREATE TABLE repositories (
    id                  BIGINT PRIMARY KEY,          -- GitHub repository ID (stable across renames)
    installation_id     BIGINT NOT NULL REFERENCES installations(id),
    full_name           TEXT NOT NULL,               -- owner/name, updated on rename
    default_branch      TEXT NOT NULL,
    is_private          BOOLEAN NOT NULL,
    enabled             BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE repo_settings (
    repository_id       BIGINT PRIMARY KEY REFERENCES repositories(id),
    model               TEXT NOT NULL DEFAULT 'claude-opus-5-5',
    effort              TEXT NOT NULL DEFAULT 'high',
    min_severity        TEXT NOT NULL DEFAULT 'low' CHECK (min_severity IN ('high', 'medium', 'low')),
    max_comments        INT  NOT NULL DEFAULT 20 CHECK (max_comments BETWEEN 1 AND 100),
    ignore_paths        TEXT[] NOT NULL DEFAULT '{}',   -- glob patterns
    review_drafts       BOOLEAN NOT NULL DEFAULT false,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE suppression_rules (
    id                  BIGSERIAL PRIMARY KEY,
    repository_id       BIGINT NOT NULL REFERENCES repositories(id),
    category            TEXT,                         -- NULL = any category
    path_glob           TEXT,                         -- NULL = any path
    description         TEXT NOT NULL,                -- "missing type hints", shown to the model too
    created_from        TEXT NOT NULL CHECK (created_from IN ('feedback', 'admin')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Pull requests and review runs

```sql
CREATE TABLE pull_requests (
    id                  BIGSERIAL PRIMARY KEY,
    repository_id       BIGINT NOT NULL REFERENCES repositories(id),
    number              INT NOT NULL,
    title               TEXT NOT NULL,
    author_login        TEXT NOT NULL,
    state               TEXT NOT NULL CHECK (state IN ('open', 'closed', 'merged')),
    UNIQUE (repository_id, number)
);

CREATE TABLE review_runs (
    id                  UUID PRIMARY KEY,
    pull_request_id     BIGINT NOT NULL REFERENCES pull_requests(id),
    head_sha            TEXT NOT NULL,
    base_sha            TEXT NOT NULL,
    previous_run_id     UUID REFERENCES review_runs(id),   -- for incremental re-review
    status              TEXT NOT NULL CHECK (status IN ('queued', 'running', 'posted', 'failed', 'cancelled')),
    verdict             TEXT CHECK (verdict IN ('changes_requested', 'commented', 'no_issues_found')),
    summary             TEXT,
    files_reviewed      INT NOT NULL DEFAULT 0,
    files_skipped       JSONB NOT NULL DEFAULT '[]',       -- [{path, reason}]
    filtered            JSONB NOT NULL DEFAULT '{}',       -- {not_in_diff: 2, duplicate: 1, ...}
    github_review_id    BIGINT,                            -- set once posted
    error_code          TEXT,                              -- refused, truncated, github_error, ...
    started_at          TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (pull_request_id, head_sha)                     -- one review per commit
);

CREATE TABLE review_comments (
    id                  BIGSERIAL PRIMARY KEY,
    review_run_id       UUID NOT NULL REFERENCES review_runs(id),
    path                TEXT NOT NULL,
    line                INT NOT NULL,
    severity            TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    category            TEXT NOT NULL,
    title               TEXT NOT NULL,
    body                TEXT NOT NULL,
    suggestion          TEXT NOT NULL DEFAULT '',
    origin              TEXT NOT NULL CHECK (origin IN ('model', 'secret_scan')),
    github_comment_id   BIGINT,
    fingerprint         TEXT NOT NULL      -- hash of path + normalized line text + title, to avoid repeating a comment
);

CREATE TABLE comment_feedback (
    id                  BIGSERIAL PRIMARY KEY,
    review_comment_id   BIGINT NOT NULL REFERENCES review_comments(id),
    kind                TEXT NOT NULL CHECK (kind IN ('thumbs_up', 'thumbs_down', 'resolved_with_change', 'resolved_without_change')),
    github_user_id      BIGINT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Usage and webhooks

```sql
CREATE TABLE model_calls (
    id                  BIGSERIAL PRIMARY KEY,
    review_run_id       UUID NOT NULL REFERENCES review_runs(id),
    model               TEXT NOT NULL,             -- the model that served it (can differ after a fallback)
    effort              TEXT NOT NULL,
    input_tokens        INT NOT NULL,
    cache_read_tokens   INT NOT NULL DEFAULT 0,
    output_tokens       INT NOT NULL,
    stop_reason         TEXT NOT NULL,
    latency_ms          INT NOT NULL,
    request_id          TEXT,                      -- for support tickets with the API provider
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE webhook_deliveries (
    delivery_id         UUID PRIMARY KEY,          -- X-GitHub-Delivery header
    installation_id     BIGINT,
    event               TEXT NOT NULL,
    action              TEXT,
    received_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

## Indexes

```sql
CREATE INDEX ON repositories (installation_id);
CREATE INDEX ON review_runs (pull_request_id, created_at DESC);
CREATE INDEX ON review_runs (status) WHERE status IN ('queued', 'running');
CREATE INDEX ON review_comments (review_run_id);
CREATE INDEX ON review_comments (fingerprint);
CREATE INDEX ON comment_feedback (review_comment_id);
CREATE INDEX ON model_calls (review_run_id);
CREATE INDEX ON webhook_deliveries (received_at);   -- for cleanup
```

## What is *not* stored

The most sensitive thing this product touches is customer source code. Store as little of it as you can:

| Data | Stored? | Why |
|---|---|---|
| Full diffs and file contents | **No** (or a short-lived cache, for example 24 hours, keyed by commit SHA) | Fetch from GitHub when needed; the repository is the source of truth |
| Comment text, path, line | Yes | It's the product, and needed for feedback and metrics |
| A short code snippet around each comment | Optional, a few lines | Useful for the dashboard and for evals; delete with the review run |
| Detected secret values | **Never** | Store only path, line and the kind of secret |
| Prompts and model responses | No, by default | Log token counts and IDs; offer an opt-in debug mode with a short retention |

## Multi-tenant isolation

- Every query from the dashboard is scoped by `installation_id`, taken from the signed-in user's membership, never from the request.
- Add PostgreSQL row-level security on the tenant tables as a second guard: `USING (installation_id = current_setting('app.installation_id')::bigint)` (join through `repositories` for tables without the column, or denormalize the column onto them).
- Workers act with an **installation token** for that installation only. A job for installation A can't read installation B's repositories, because GitHub won't let that token.
- When an App is uninstalled (`installation` webhook with action `deleted`), stop all jobs for it and delete its data after the retention period you promised.

## Retention and deletion

| Data | Default retention |
|---|---|
| Webhook deliveries | 7 days |
| Cached diffs and file contents | 24 hours |
| Review runs, comments, feedback | 12 months, or until the repository is removed |
| Model call usage rows | 24 months (billing) |
| Everything for an uninstalled installation | 30 days, then deleted |

## MVP vs production

| MVP (SQLite) | Production |
|---|---|
| `reviews` table: one row per review, including the **redacted** diff text so the page can draw it again | `review_runs` without diff text; the diff is fetched from GitHub |
| `review_comments` table | `review_comments` plus `fingerprint`, `github_comment_id` and feedback |
| No tenants, repositories or settings (settings are environment variables) | `installations`, `repositories`, `repo_settings`, `suppression_rules` |
| Token counts on the review row | `model_calls` per call, with model, stop reason and latency |
