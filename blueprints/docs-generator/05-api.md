# 5. API

The production API below is the full design; the MVP implements a subset ([MVP endpoints](#mvp-endpoints)). All requests are authenticated with a session cookie (web app) or a bearer token (CLI and CI), and every route is scoped to the caller's organization.

## Projects

### Create

```http
POST /v1/projects
Content-Type: application/json

{
  "source": "github_app",
  "repo_full_name": "acme/notes-api",
  "audience": "users",
  "notes": "Used by the clinic's front desk. Runs on one small VPS."
}
```

`source` is `github_app` (a repository the organization's installation can read), `github_public` (with `"url": "https://github.com/owner/repo"`), or `upload` (a separate multipart endpoint, `POST /v1/projects/upload`, with the zip as `file`).

**202 Accepted**

```json
{
  "id": "prj_6f1c...",
  "run": {"id": "run_91ab...", "kind": "full", "status": "queued", "commit_sha": "4f2e9c1"},
  "links": {"self": "/v1/projects/prj_6f1c...", "run": "/v1/runs/run_91ab..."}
}
```

Creating a project starts its first run. A GitHub project pins the commit it documents.

### Progress

```http
GET /v1/runs/run_91ab...
```

```json
{
  "id": "run_91ab...",
  "status": "writing",
  "stats": {"files": 64, "symbols": 112, "routes": 14, "env": 9, "redaction_count": 1,
            "context": {"whole": 41, "cut": 1, "outline_only": 22, "estimated_tokens": 31200}},
  "usage": null
}
```

The web app also gets progress over server-sent events (`GET /v1/runs/{id}/events`): `fetching`, `writing`, `ready` or `failed`.

### Result

```http
GET /v1/projects/prj_6f1c.../docs
```

```json
{
  "run_id": "run_91ab...",
  "status": "ready",
  "readme_text": "# notes-api\n\nA small HTTP API for personal notes...",
  "readme_edited": false,
  "flags": [],
  "page_flags": [],
  "open_questions": ["Which Python versions are supported? Only the Dockerfile names one (3.12)."],
  "run_notes": [],
  "evidence": [{"text": "Create, list, read and delete notes through a JSON API.",
                "evidence": [{"id": "R2", "label": "GET /notes", "url": "https://github.com/acme/notes-api/blob/4f2e9c1/app/routers/notes.py#L25"}]}],
  "can_export": true,
  "usage": {"model_calls": 1, "input_tokens": 31900, "output_tokens": 10200, "cost_usd": 0.3316}
}
```

`GET /v1/projects/{id}/files` returns every file the export would hold, for the preview.

## Editing and regenerating

```http
PUT /v1/projects/prj_6f1c.../readme
Content-Type: application/json

{"text": "# notes-api\n\n..."}
```

The README is checked again and the response has the new `flags` and `can_export`. Each save is stored in `readme_edits`.

```http
POST /v1/projects/prj_6f1c.../regenerate
Content-Type: application/json

{"audience": "contributors", "notes": "Uni final year project.", "discard_edits": true}
```

A regenerate replaces the README. If it was edited, the request must say `"discard_edits": true`, or it gets **409** `has_edits`.

## Export

```http
GET /v1/projects/prj_6f1c.../export.zip
```

A zip with `README.md`, `docs/index.md`, `docs/api/*.md` and `mkdocs.yml`. **409** `blocking_flags` while any blocking flag remains.

```http
POST /v1/projects/prj_6f1c.../pull-requests
```

```json
{"branch": "docs/update-4f2e9c1", "pr_url": "https://github.com/acme/notes-api/pull/42", "pr_state": "open"}
```

Needs PR mode on the installation. The app creates a branch from the documented commit, commits the files, and opens a pull request for a person to review. It never pushes to the default branch. **409** `blocking_flags` applies here too.

## Drift checks

GitHub sends push events to the app's webhook:

```http
POST /v1/github/webhook
X-GitHub-Event: push
X-Hub-Signature-256: sha256=...
```

The signature is checked with the webhook secret before anything else. For each project on that repository with `drift_check` on, the worker:

1. downloads the changed files at the pushed commit and extracts facts (no model call);
2. runs the checks on the project's current README against the new facts;
3. reports a GitHub check run: success, or failure with the blocking flags as annotations on the README lines.

```http
GET /v1/projects/prj_6f1c.../drift-checks?limit=20
```

```json
{"items": [{"commit_sha": "a1b2c3d", "blocking_count": 1,
            "flags": [{"code": "broken_command", "line": 24,
                       "detail": "`npm run build`: package.json has no \"build\" script (it has: dev, start, test)"}]}]}
```

## Errors

Errors are JSON with a `detail` message written for people:

| Status | When | Example `detail` |
|---|---|---|
| 400 | Bad JSON | `Request body is not valid JSON.` |
| 401 | No or expired session | `Sign in again.` |
| 403 | GitHub reading turned off, or the installation can't read the repository | `Reading from GitHub is turned off on this server (DOCS_ALLOW_GITHUB).` |
| 404 | Unknown project, or a repository that doesn't exist or isn't public | `Repository or branch not found. The MVP reads public repositories only.` |
| 409 | Not ready, edited README on regenerate, blocking flags on export, retry of a run that didn't fail | `Fix the problems marked as blocking before exporting.` |
| 413 | The repository download is too large | `The repository is larger than 20 MB (DOCS_MAX_UPLOAD_MB).` |
| 422 | Bad input: not a zip, bad link, unknown audience, notes too long | `This file isn't a valid zip archive.` |
| 429 | Plan limit reached | `You have used your 30 runs this month.` |
| 502 / 503 | Claude API or GitHub errors | `The Claude API is rate limiting us. Please try again in a minute.` |

Failures inside a background run don't become HTTP errors: the run is `failed` and its `error` says why, for example `Claude declined to document this repository.` or `The docs were cut off before they finished. Please retry.`

## OpenAPI excerpt

```yaml
openapi: 3.1.0
info: {title: AI Docs Generator, version: 1.0.0}
paths:
  /v1/projects:
    post:
      summary: Create a project and start its first run
      requestBody:
        required: true
        content:
          application/json:
            schema: {$ref: '#/components/schemas/NewProject'}
      responses:
        '202': {description: Run queued}
        '422': {description: Bad input}
  /v1/projects/{id}/readme:
    put:
      summary: Save the developer's README; it is checked again
      parameters: [{name: id, in: path, required: true, schema: {type: string}}]
      requestBody:
        content:
          application/json:
            schema:
              type: object
              required: [text]
              properties: {text: {type: string, maxLength: 200000}}
      responses:
        '200': {description: The project with new flags}
        '409': {description: Not ready}
components:
  schemas:
    NewProject:
      type: object
      required: [source]
      properties:
        source: {type: string, enum: [github_app, github_public]}
        repo_full_name: {type: string}
        url: {type: string, maxLength: 400}
        audience: {type: string, enum: [users, contributors], default: users}
        notes: {type: string, maxLength: 2000}
    Flag:
      type: object
      required: [code, message, blocking, detail]
      properties:
        code: {type: string, enum: [secret, placeholder, broken_command, command_placeholder, pipe_to_shell,
                                    unknown_link, unknown_path, unknown_name, unknown_route, undocumented_env]}
        message: {type: string}
        blocking: {type: boolean}
        detail: {type: string}
        line: {type: [integer, 'null']}
```

## MVP endpoints

The MVP has no login and no `/v1` prefix. FastAPI also serves interactive docs at `/docs`.

| Method | Path | What it does |
|---|---|---|
| `GET` | `/health` | Status, model, and whether GitHub links are allowed |
| `GET` | `/api/samples` | The bundled sample repositories |
| `POST` | `/api/projects` | `{"source": "sample", "sample": "notes-api"}` or `{"source": "github", "url": "..."}`, plus `audience` and `notes`. **202** |
| `POST` | `/api/projects/upload` | Multipart: `file` (a .zip), `audience`, `notes`. **202** |
| `GET` | `/api/projects` | The project list |
| `GET` | `/api/projects/{id}` | Status, docs, README, flags, stats, usage, `can_export` |
| `GET` | `/api/projects/{id}/files` | Every file the export holds |
| `PUT` | `/api/projects/{id}/readme` | `{"text": "..."}`; checked again |
| `POST` | `/api/projects/{id}/regenerate` | `{"audience", "notes", "discard_edits"}`. **202** |
| `POST` | `/api/projects/{id}/retry` | Only for a failed run. **202** |
| `GET` | `/api/projects/{id}/export` | The zip, or **409** while blocking flags remain |
| `DELETE` | `/api/projects/{id}` | Deletes the project, its copy of the repository and the docs. **204** |
| `GET` | `/` | The web page |
