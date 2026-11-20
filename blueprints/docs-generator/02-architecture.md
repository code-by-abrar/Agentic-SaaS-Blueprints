# 2. Architecture

## System overview

```mermaid
flowchart LR
    D[Developer] -->|zip, GitHub link<br/>or GitHub App| API[API]
    GH[GitHub] -->|push webhook| API
    API --> Q[Job queue]
    Q --> W[Worker]
    W --> I[Ingest<br/>code: limits, skips,<br/>secret redaction]
    I --> F[Fact extractor<br/>code: symbols, routes,<br/>env vars, scripts]
    F --> P[Context packer<br/>code: repo map plus<br/>whole files]
    P --> C[Docs writer<br/>Claude, one call,<br/>structured output]
    C --> R[Renderer<br/>code: IDs to names,<br/>tables, pages]
    R --> K[Checks<br/>code: commands, paths,<br/>links, names, secrets]
    K --> DB[(PostgreSQL)]
    I --> S[(Object storage<br/>snapshots)]
    D -->|review and edit| API
    API -->|zip or<br/>pull request| D
```

The repository is read once into a **snapshot**: the text files Claude may see, with secrets redacted, plus the list of what was left out and why. Everything after that works on the snapshot, never on the live repository, and nothing from the repository is ever executed.

## Components

| Component | MVP | Production |
|---|---|---|
| Web app | One HTML page served by FastAPI | Next.js app: projects, review screen, diff view, settings |
| API | FastAPI, background threads | FastAPI behind a load balancer |
| Ingest | `ingest.py`: zip in memory, folder for samples; `github.py`: public zipball | Plus a GitHub App: installation tokens, read-only contents, a pinned commit SHA |
| Fact extractor | `facts.py`: Python `ast`, JavaScript and TypeScript regular expressions, manifests | tree-sitter grammars for more languages; OpenAPI files read directly when present |
| Context packer | `context.py`: repo map, then whole files by priority, within a character budget | Same, with token counting through the API for exact budgets |
| Docs writer | `writer.py`: one streamed structured-output call | Same; a cheap incremental call for new symbols after a push |
| Renderer | `render.py`: README, API pages, `mkdocs.yml`, zip | Plus a pull request through the GitHub App, and a docs site preview |
| Checks | `checks.py`: pure functions | Same code, also run on every push as a GitHub check |
| Storage | SQLite, snapshot as a zlib blob | PostgreSQL for projects and runs; object storage for snapshots, with a lifecycle rule |
| Queue | A small thread pool (2 runs at a time) | Redis or SQS with workers that scale on queue depth |

## Project lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: zip or sample read
    [*] --> fetching: GitHub link
    fetching --> queued: snapshot saved
    fetching --> failed: download error
    queued --> writing: worker picks it up
    writing --> ready: docs rendered and checked
    writing --> failed: refusal, cut off, API error
    failed --> queued: retry
    ready --> queued: regenerate
    ready --> ready: README edited, checked again
```

- A zip is read **before** the project is created, so a bad zip is a clear error at once and nothing is stored.
- A GitHub link is queued as `fetching`; the download happens in the worker. A retry after a failed download downloads again.
- `ready` is the only state where the README can be edited or exported. A regenerate needs a confirmation if the README was edited, because it replaces the edits.
- At startup, any project still `queued`, `fetching` or `writing` is marked `failed` ("Interrupted: the server stopped before this finished. Press Retry."), so nothing is stuck forever.

## Request flow: one repository

```mermaid
sequenceDiagram
    participant U as Developer
    participant API as API
    participant W as Worker
    participant C as Claude
    participant K as Checks

    U->>API: POST /api/projects (sample or GitHub link) or /upload (zip)
    API->>API: read the zip in memory, skip and redact, extract facts
    API-->>U: 202 with the project, then poll GET /api/projects/{id}
    W->>W: pack the context, tree and facts, then whole files until the budget is used
    W->>C: instructions + repository, then audience, notes and the IDs to describe
    C-->>W: JSON matching the schema, prose plus fact IDs
    W->>W: drop unknown IDs, render README, API pages, mkdocs.yml
    W->>K: check the README and the pages
    K-->>W: flags with line numbers
    U->>API: PUT /api/projects/{id}/readme (checked again)
    U->>API: GET /api/projects/{id}/export (refused while blocking flags remain)
```

## Reading a repository safely

The repository is untrusted input in three ways: it can attack the server (a zip bomb, a path like `../../etc/passwd`), it can leak secrets (a committed `.env` or key), and it can attack the model (text written to steer AI tools). Ingest handles the first two before any other code sees the files.

| Threat | Defence | Where |
|---|---|---|
| Zip slip (`../`, absolute paths) | Paths are cleaned; anything that could leave the repository is skipped and listed | `safe_path()` |
| Symbolic links | Skipped, never followed | `read_zip()`, `read_dir()` |
| Zip bomb | Entry count limit; size checked on bytes actually read (one byte past the limit), not on the size the zip claims; total text limit | `MAX_ZIP_ENTRIES`, `DOCS_MAX_FILE_KB`, `DOCS_MAX_REPO_CHARS` |
| Huge repositories | File limit; dependency and build folders, lockfiles, binaries and minified files skipped | `SKIP_DIRS`, `LOCKFILES` |
| Committed secrets | `.env`, keys and credential files are never read; known formats inside other files are replaced with `[REDACTED_SECRET]` before the text is stored or sent | `redact.py` |
| Server-side request forgery | The server builds the GitHub URL from a strict owner/repo pattern and follows redirects one hop at a time, only to GitHub's download hosts | `github.py` |
| Running untrusted code | Nothing is installed, imported or run. Python is read with `ast.parse`, JavaScript with regular expressions | `facts.py` |

Every skipped file is listed with its reason, so the developer can see what the docs are (and aren't) based on.

## Facts, IDs and the context

`facts.py` turns the snapshot into facts, each with a short ID that follows sorted paths, so the same repository always gets the same IDs:

| ID | Fact | Found from |
|---|---|---|
| F3 | A file: path, language, role (readme, manifest, entry, source, test, docs, license) | The path and extension |
| D1 | A folder (top two levels) | The paths |
| S12 | A public function, class or method: signature, line, first paragraph of its docstring | `ast` for Python; regular expressions for exported JavaScript and TypeScript |
| R2 | An HTTP route: method, full path with router prefixes, handler, line | FastAPI and Flask decorators with `include_router` and blueprint prefixes; Express routes with `app.use` mounts |
| E1 | An environment variable: default, where it is read, listed in the example file or not | `os.getenv`, `os.environ`, small `_env_int`-style helpers, `process.env`, `.env.example` |
| - | Scripts, Makefile targets, dependencies, Python and Node versions, Dockerfile and ports, compose file, license | `package.json`, `pyproject.toml`, `requirements*.txt`, `Makefile`, `Dockerfile` |

`context.py` packs this into one prompt block, always in the same order: the **tree** (every file and folder with its ID), the **facts**, then **whole files** by priority (README, manifests, entry points, docs, source, tests) until the character budget is used. A file that doesn't fit stays in the tree and its symbols stay in the facts, so Claude knows it exists and what it defines. This is the "repo map" idea: a 1,000-file repository fits as an outline even when its code doesn't. Files go in by priority but are written in path order, so the text depends only on which files fit.

## The rendering and checking pipeline

1. **Validate the shape.** The API guarantees the JSON matches the schema; a Pydantic model checks it again in case it ever doesn't.
2. **Keep only what the repository backs** (`resolve()`): unknown IDs are dropped; a feature or requirement that points to nothing in the code is left out; descriptions are kept only for the items Claude was asked to describe, so an author's docstring is never replaced; IDs written into the prose are removed.
3. **Render** (`render.py`): the README sections, with the configuration table, route table and project structure built from facts; one API page per module with signatures and source links; `mkdocs.yml`; `docs/index.md` with links moved one folder down.
4. **Check** (`checks.py`): walk the README's shell commands in order like a reader typing them (tracking `cd`, `git clone`, files created by `cp` or `python -m venv`), then the prose, links and secrets. Each flag has a code, a message, the detail and a line number.
5. **Review.** The developer reads the flags and the "questions for you", edits, saves (checked again), and exports.

## Exporting

| Output | MVP | Production |
|---|---|---|
| Zip | `README.md`, `docs/index.md`, `docs/api/*.md`, `mkdocs.yml`; same files and time give the same bytes | Same |
| Pull request | - | A branch `docs/update-<short sha>` and a PR through the GitHub App; never the default branch |
| Docs site | `mkdocs.yml` with the built-in readthedocs theme and no plugins | `mkdocs build` in a sandboxed container with no network and no plugins from the repository, then a preview URL |

The API pages are rebuilt from the stored docs and facts at export time; only the README is the developer's edited text.

## Technology choices

| Choice | Why |
|---|---|
| One structured-output call, not an agent with file tools | The repository fits as a map plus the most useful files, so one call sees what it needs. One call is cheaper, faster, repeatable and easy to test ([03-agents.md](03-agents.md#why-not-an-agent)) |
| `ast` and regular expressions, not running anything | Safe on untrusted code and needs no toolchain. A missed symbol is a gap in the docs, never a wrong claim |
| tree-sitter in production | One parser library for many languages, still without executing code |
| Object storage for snapshots | A snapshot is written once and read whole. It is the part of the system with the most sensitive data, so it gets its own lifecycle rule |
| MkDocs with the readthedocs theme | Built in, no plugins to install, Markdown the README already uses |
| GitHub App, not personal tokens | Per-repository installation, short-lived tokens, read-only contents unless PR mode is on |

## Scaling notes

- **The worker is I/O bound** (the Claude call takes one to three minutes). Scale workers on queue depth; the MVP runs two at a time.
- **Snapshot size is bounded** by `DOCS_MAX_REPO_CHARS` (5 million characters) and compresses about 4 to 1.
- **Context size is bounded** by `DOCS_MAX_CONTEXT_CHARS` (240,000 characters, about 60,000 to 70,000 tokens), which keeps the cost of one run predictable ([07-cost.md](07-cost.md)).
- **Push webhooks are cheap** if the drift check runs first: it is code only. A model call only happens when there are new undocumented symbols or the developer asks for a full run.
- **Rate limits.** Spread runs across a queue with a per-organization concurrency limit; a 429 from the Claude API fails the run with a clear message and can be retried.
