# 4. Data Model

The production design uses PostgreSQL for everything people query, and object storage for repository snapshots. The MVP keeps it all in one SQLite table (see [MVP vs production](#mvp-vs-production)).

## Entity relationships

```mermaid
erDiagram
    ORGANIZATION ||--o{ MEMBERSHIP : has
    USER ||--o{ MEMBERSHIP : has
    ORGANIZATION ||--o{ GITHUB_INSTALLATION : connects
    ORGANIZATION ||--o{ PROJECT : owns
    GITHUB_INSTALLATION ||--o{ PROJECT : "reads from"
    PROJECT ||--o{ RUN : has
    RUN ||--o| DOCS_VERSION : produces
    DOCS_VERSION ||--o{ README_EDIT : "edited by"
    DOCS_VERSION ||--o{ EXPORT : "exported as"
    PROJECT ||--o{ DRIFT_CHECK : "checked on push"
    RUN ||--o{ LLM_CALL : made

    PROJECT {
        uuid id PK
        uuid organization_id FK
        text source
        text repo_full_name
        text default_audience
    }
    RUN {
        uuid id PK
        uuid project_id FK
        text status
        text commit_sha
        text snapshot_key
    }
    DOCS_VERSION {
        uuid id PK
        uuid run_id FK
        text readme_ai
        text readme_text
        jsonb flags
    }
    DRIFT_CHECK {
        uuid id PK
        uuid project_id FK
        text commit_sha
        int blocking_count
    }
```

## Tables

### Organizations, users and GitHub

```sql
CREATE TABLE organizations (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    plan        TEXT NOT NULL DEFAULT 'free' CHECK (plan IN ('free', 'pro', 'team')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email       TEXT NOT NULL UNIQUE,
    github_id   BIGINT UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE memberships (
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('owner', 'member')),
    PRIMARY KEY (organization_id, user_id)
);

-- One row per GitHub App installation. No token is stored: installation tokens are
-- requested when needed and expire after an hour.
CREATE TABLE github_installations (
    id               BIGINT PRIMARY KEY,           -- GitHub's installation ID
    organization_id  UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    account_login    TEXT NOT NULL,
    pr_mode          BOOLEAN NOT NULL DEFAULT false, -- pull request permission granted
    suspended_at     TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Projects and runs

```sql
CREATE TABLE projects (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    source           TEXT NOT NULL CHECK (source IN ('upload', 'github_public', 'github_app')),
    installation_id  BIGINT REFERENCES github_installations(id) ON DELETE SET NULL,
    repo_full_name   TEXT,                 -- owner/repo for GitHub sources
    default_branch   TEXT,
    default_audience TEXT NOT NULL DEFAULT 'users' CHECK (default_audience IN ('users', 'contributors')),
    dev_notes        TEXT NOT NULL DEFAULT '',
    drift_check      BOOLEAN NOT NULL DEFAULT true,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at       TIMESTAMPTZ           -- soft delete; snapshots are removed at once
);

-- One generation: a full run, an incremental update, or a regenerate.
CREATE TABLE runs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind             TEXT NOT NULL CHECK (kind IN ('full', 'regenerate', 'incremental')),
    status           TEXT NOT NULL CHECK (status IN ('queued', 'fetching', 'writing', 'ready', 'failed')),
    commit_sha       TEXT,                 -- the exact commit documented (GitHub sources)
    audience         TEXT NOT NULL,
    snapshot_key     TEXT,                 -- object storage key of the compressed snapshot
    facts_key        TEXT,                 -- object storage key of the facts JSON
    stats            JSONB NOT NULL DEFAULT '{}',  -- counts, skipped files, redactions, context report
    model            TEXT,
    error            TEXT,
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every model call, for cost tracking and evals.
CREATE TABLE llm_calls (
    id                    BIGSERIAL PRIMARY KEY,
    run_id                UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    model                 TEXT NOT NULL,   -- the model that answered (a fallback may differ)
    input_tokens          INT NOT NULL,
    output_tokens         INT NOT NULL,
    cache_read_tokens     INT NOT NULL DEFAULT 0,
    cache_write_tokens    INT NOT NULL DEFAULT 0,
    cost_usd              NUMERIC(10, 5),
    stop_reason           TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Docs, edits and exports

```sql
CREATE TABLE docs_versions (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id           UUID NOT NULL UNIQUE REFERENCES runs(id) ON DELETE CASCADE,
    docs             JSONB NOT NULL,       -- the model's docs after resolve(): prose plus fact IDs
    run_notes        JSONB NOT NULL DEFAULT '[]',  -- what code left out, and why
    readme_ai        TEXT NOT NULL,        -- never changed: the eval baseline
    readme_text      TEXT NOT NULL,        -- the developer's current version
    flags            JSONB NOT NULL DEFAULT '[]',
    page_flags       JSONB NOT NULL DEFAULT '[]',
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Each save of the README, so a reviewer can see what the developer changed and why flags moved.
CREATE TABLE readme_edits (
    id               BIGSERIAL PRIMARY KEY,
    docs_version_id  UUID NOT NULL REFERENCES docs_versions(id) ON DELETE CASCADE,
    user_id          UUID REFERENCES users(id) ON DELETE SET NULL,
    readme_text      TEXT NOT NULL,
    blocking_count   INT NOT NULL,
    warning_count    INT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE exports (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    docs_version_id  UUID NOT NULL REFERENCES docs_versions(id) ON DELETE CASCADE,
    kind             TEXT NOT NULL CHECK (kind IN ('zip', 'pull_request')),
    branch           TEXT,                 -- docs/update-<short sha>
    pr_url           TEXT,
    pr_state         TEXT CHECK (pr_state IN ('open', 'merged', 'closed')),
    created_by       UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The drift check on a push: code only, no model call.
CREATE TABLE drift_checks (
    id               BIGSERIAL PRIMARY KEY,
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    commit_sha       TEXT NOT NULL,
    flags            JSONB NOT NULL,
    blocking_count   INT NOT NULL,
    check_run_id     BIGINT,               -- the GitHub check run it reported to
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, commit_sha)
);
```

**Why the snapshot is not in PostgreSQL:** it is the largest and most sensitive piece of data (the repository's source code), it is written once and read whole, and it should disappear on its own schedule. Object storage with a lifecycle rule does all three; a database row would sit in every backup.

**Why `readme_ai` is never changed:** the difference between what the model wrote and what the developer exported is the best measure of draft quality you will ever get ([09-risks-evals.md](09-risks-evals.md)).

## Indexes

```sql
CREATE INDEX idx_projects_org ON projects (organization_id) WHERE deleted_at IS NULL;
CREATE INDEX idx_runs_project ON runs (project_id, created_at DESC);
CREATE INDEX idx_runs_running ON runs (status) WHERE status IN ('queued', 'fetching', 'writing');
CREATE INDEX idx_llm_calls_run ON llm_calls (run_id);
CREATE INDEX idx_llm_calls_month ON llm_calls (created_at);
CREATE INDEX idx_drift_project ON drift_checks (project_id, created_at DESC);
```

## Key queries

```sql
-- The latest docs of a project, for the review screen.
SELECT d.*
FROM docs_versions d
JOIN runs r ON r.id = d.run_id
WHERE r.project_id = $1 AND r.status = 'ready'
ORDER BY r.created_at DESC
LIMIT 1;

-- LLM cost per organization this month: the number that decides if a plan is profitable.
SELECT p.organization_id, SUM(c.cost_usd) AS cost_usd, COUNT(DISTINCT r.id) AS runs
FROM llm_calls c
JOIN runs r ON r.id = c.run_id
JOIN projects p ON p.id = r.project_id
WHERE c.created_at >= date_trunc('month', now())
GROUP BY p.organization_id;

-- Draft quality: how much developers change the AI README before export.
SELECT r.model, AVG(length(d.readme_text) - length(d.readme_ai)) AS avg_length_change,
       AVG(CASE WHEN d.readme_text = d.readme_ai THEN 1 ELSE 0 END) AS exported_unchanged
FROM docs_versions d
JOIN runs r ON r.id = d.run_id
JOIN exports e ON e.docs_version_id = d.id
GROUP BY r.model;
```

## Multi-tenant isolation

- Every query goes through `organization_id`. Row-level security in PostgreSQL enforces it as a second line: `CREATE POLICY org_isolation ON projects USING (organization_id = current_setting('app.org_id')::uuid)`.
- Snapshot keys include the organization: `snapshots/<org_id>/<project_id>/<run_id>.json.zst`. The worker's storage role can only read and write under that prefix for the run it is processing.
- GitHub installation tokens are requested per job and never stored. A token from one installation can't read another's repositories.
- Prompt caches are per workspace on the Claude API and never shared across organizations; there is nothing to isolate there.

## Retention and deletion

| Data | Kept | Why |
|---|---|---|
| Snapshots (source code) | 30 days after the run, then deleted by a lifecycle rule; at once when the project is deleted | Needed for edits and regenerates; source code should not linger |
| Facts | Same as the snapshot | They contain names and signatures from the code |
| Docs versions and edits | Until the project is deleted | The developer's work |
| LLM call records | 13 months, no content | Cost and usage reports |
| Drift checks | 90 days | Recent history is enough |

Deleting a project deletes its snapshots and facts immediately and its rows after 30 days (soft delete for undo). Repository content is never used to train models. The Claude API's own data retention and zero-data-retention options are part of the security review for teams with private code.

## MVP vs production

| | MVP | Production |
|---|---|---|
| Database | One SQLite table, `projects` | The tables above in PostgreSQL |
| Snapshot | A zlib-compressed JSON blob in the row (`snapshot`), with the facts | Object storage with a lifecycle rule |
| Runs | One current state per project; a regenerate replaces the docs | A row per run; old versions stay |
| Usage | Summed per project (`usage_json`) | Per call (`llm_calls`) |
| Edits | The current README and an "edited" flag | Every save in `readme_edits` |
| Users | None | Organizations, users, memberships |

The MVP schema is in [`mvp/app/db.py`](mvp/app/db.py).
