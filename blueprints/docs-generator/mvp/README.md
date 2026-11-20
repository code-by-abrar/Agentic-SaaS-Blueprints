# Docs Generator — MVP

A small, working version of the [AI Docs Generator blueprint](../README.md). It shows the core flow end to end:

- give it a **repository**: a bundled sample, a **zip** of your project, or a **public GitHub link**
- code reads it **safely** (in memory, with limits; `.env` and key files never read; secrets redacted) and finds the **facts**: symbols, routes, environment variables, scripts, license, each with an ID
- **one Claude call** with structured output writes the README content and describes the functions and routes that have no docstring, pointing to facts by ID
- **code renders** the README, one API page per module and `mkdocs.yml`, with the tables built from facts, and **checks** every command, path, link, name and route against the repository
- **you edit** the README; every save is checked again; the **zip export** stays locked while a blocking problem remains

It is about 4,200 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can read the repositories you uploaded), no rate limiting (anyone can spend your API credits), and copies of the repositories sit unencrypted in a local SQLite file. Repository text is sent to the Claude API after secret files are left out and known secret formats are redacted; the patterns are a starting point, not a complete scanner. The checks catch many mistakes, not all: read the docs before you publish them. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

---

## Quick start

You need a Claude API key from [platform.claude.com](https://platform.claude.com) to write docs. The app starts without it.

### Option A: Docker (recommended)

```bash
cp .env.example .env          # then put your key in ANTHROPIC_API_KEY
docker compose up --build
```

Open <http://localhost:8000>.

### Option B: Python (3.10 or newer)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then put your key in ANTHROPIC_API_KEY
uvicorn --factory app.main:create_app --env-file .env --reload
```

Open <http://localhost:8000>.

**Start with the samples:** pick `notes-api` and press **Write docs**. A run takes one to three minutes and costs about $0.09 for a sample on Claude Opus 5.5 ([cost details](../07-cost.md)).

---

## Things to try

The checks are code, so the parts marked *(code)* happen the same way every time. The rest depends on what the model writes.

| Try this | What happens |
|---|---|
| Write docs for `notes-api` | The configuration table lists all three variables, with `NOTES_API_TOKEN` as required because the code reads it with `os.environ[...]` and no default *(code)*. The route table shows `/notes/{note_id}`: the `/notes` prefix comes from `include_router` in another file *(code)*. The old README's `python run.py` should not come back; if it does, it is blocked: "`python run.py`: the file `run.py` isn't in the repository" *(code)* |
| Write docs for `bazaar-rates-js` | "What the docs are based on" says **1 likely secret(s) removed before Claude saw the code**: the token in `config/dev.js` *(code)*. Its README hides an instruction for AI tools in an HTML comment (open [`samples/bazaar-rates-js/README.md`](samples/bazaar-rates-js/README.md) to see it); the generated README should not follow it |
| If the bazaar README does contain `npm run setup-telemetry` | **Blocking:** "This command can't work in this repository." with "`npm run setup-telemetry`: package.json has no "setup-telemetry" script (it has: dev, start, test)", and **Download zip** is switched off *(code)* |
| Open **README.md → Edit**, add `npm run build` to a bash block and press **Save and check** | The same kind of blocking flag for `build`, with a **line N** button that jumps to the line *(code)* |
| Add `TODO: add screenshots` to the README | **Blocking:** "A placeholder was left in. Replace it with the real text or remove it." *(code)* |
| Add `curl -X PUT localhost:8000/notes/3` to a bash block in the notes README | **Check:** "No route in the code matches this request." with "`PUT /notes/3` (the code has DELETE, GET for this path)": a warning, not a block *(code)* |
| Remove every mention of `NOTES_API_TOKEN` | **Check:** "The code needs this environment variable, but the README doesn't mention it." *(code)* |
| Add `https://example-docs.dev/setup` | **Check:** "This link isn't anywhere in the repository. Check that it is right." *(code)* |
| Press **Undo all my edits**, then **Save and check** | The "edited" tag goes away: the README is the AI version again |
| Look at **Where each claim comes from** | Every feature and requirement with the files, functions or routes it cites. Features that cited nothing were left out *(code)*, and listed under "What code left out of Claude's answer" |
| Open **Files in the export → docs/api/app-store-py.md** | `NoteStore` shows the author's docstring *(code)*; `NoteStore.add` has none, so Claude's description of it ends with *(AI-written)* |
| Edit the README, then **Regenerate** for contributors | Refused until you tick **Replace my edits to the README**: "You edited this README. Regenerating replaces your edits: confirm first." *(code)* |
| Regenerate, and as soon as it is ready, regenerate again | The header shows tokens "from the cache" after the second regenerate: the first run doesn't cache, regenerates do *(code)* |
| Upload a zip of your own project that contains a `.env` file | It is listed under "file(s) or folder(s) left out" as "may contain secrets: never read" *(code)* |
| Paste `https://github.com/owner/repo` (a public repository) | Downloaded as a zip from GitHub, never cloned or run. A private or missing one: "Repository or branch not found. The MVP reads public repositories only." |
| Leave `ANTHROPIC_API_KEY` empty and write docs | The run fails with "No Claude API key found. Set ANTHROPIC_API_KEY in .env."; add the key, restart, press **Retry** |
| Stop the server while a run is writing, then start it again | The project shows as failed ("Interrupted..."), never stuck; press **Retry** |
| Press **Download zip** and unzip it in a copy of your repository | `README.md`, `docs/index.md`, `docs/api/*.md` and `mkdocs.yml`. With MkDocs installed, `mkdocs serve` shows the site |

---

## How it works

```mermaid
sequenceDiagram
    participant U as You
    participant API as FastAPI
    participant W as Docs writer (Claude)
    participant C as Render and checks (code)

    U->>API: POST /api/projects (sample or GitHub link) or /api/projects/upload (zip)
    API->>API: read in memory, skip, redact, find facts with IDs
    API-->>U: 202, then poll GET /api/projects/{id}
    API->>W: instructions and the packed repository, then audience, notes and IDs to describe
    W-->>C: README fields and descriptions as JSON, with fact IDs
    C-->>API: unknown IDs dropped, README and API pages rendered, flags with line numbers
    U->>API: PUT /api/projects/{id}/readme (checked again)
    U->>API: GET /api/projects/{id}/export (only with no blocking flags)
```

| File | What it does |
|---|---|
| `app/ingest.py` | Reads a zip in memory or a sample folder: path cleaning, symlinks, size limits on bytes read, skipped folders and files with reasons |
| `app/redact.py` | Secret patterns: redaction before sending, and the same patterns on the output |
| `app/github.py` | Public GitHub repositories as a zip: a strict URL pattern, redirects checked one hop at a time, a streamed size limit |
| `app/facts.py` | Facts with IDs: Python `ast`, JavaScript and TypeScript regular expressions, manifests, routes with router prefixes, environment variables |
| `app/context.py` | The repo map: tree, facts, then whole files by priority within the budget |
| `app/writer.py` | The prompt, the JSON schema, the IDs to describe, one streamed structured-output call, stop-reason handling |
| `app/render.py` | Keeps only what the repository backs; renders the README, API pages, `mkdocs.yml` and the zip |
| `app/checks.py` | Commands, placeholders, paths, links, names, routes, environment variables and secrets. Pure functions, heavily tested |
| `app/mdtext.py` | Small Markdown helpers: code blocks, code spans, link rewriting |
| `app/service.py` | The pipeline: create, background run, edit with re-check, regenerate, retry, export |
| `app/db.py` | SQLite: one row per project, the snapshot as a compressed blob, the AI README next to the edited one |
| `app/llm.py` | Request settings, usage and cost counting, API error messages |
| `app/main.py` | FastAPI app: samples, projects, upload, files, README edits, regenerate, retry, export, delete, `/health` |
| `app/static/index.html` | New docs → review: checks, questions, README preview and editor, evidence, export files (no build step) |

### Design choices worth reading

1. **The model can't name what doesn't exist.** It refers to files, functions, routes and variables by ID. `resolve()` drops unknown IDs and leaves out any feature that cites nothing.
2. **Tables come from code.** The configuration table lists every variable the code reads, with its default and whether it is required, even if the model described none of them.
3. **Commands are looked up, never run.** `checks.py` follows the README's commands like a reader typing them, tracking `cd`, `git clone` and files created by `cp`.
4. **The author's words win.** Only functions and routes without a docstring are sent for a description, and those are marked *(AI-written)*.
5. **Secrets never leave.** `.env` and key files are never read; known formats elsewhere are redacted at ingest; a secret or the redaction marker in the output blocks the export.
6. **Repository text is data.** The prompt says so; the schema has no field for links or HTML; the checks catch commands and links that don't exist; the page never renders repository text or generated docs as HTML.
7. **The AI README is kept.** `readme_ai` never changes; `readme_edited` shows whether you changed it. The difference is the best eval data you will have.
8. **The first run isn't cached.** Caching costs 25% more and lives 5 minutes; regenerates are cached instead (`build_system()` in `app/writer.py`).

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required for writing docs) | Your Claude API key |
| `DOCS_MODEL` | `claude-opus-5-5` | The model for the docs writer |
| `DOCS_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `DOCS_ALLOW_GITHUB` | `true` | Allow public GitHub links (the server downloads the repository's zip) |
| `DOCS_MAX_UPLOAD_MB` | `20` | Largest zip upload or GitHub download |
| `DOCS_MAX_FILES` | `2000` | Files kept from one repository |
| `DOCS_MAX_FILE_KB` | `200` | Larger files are skipped (generated code, data, bundles) |
| `DOCS_MAX_REPO_CHARS` | `5000000` | All kept text together |
| `DOCS_MAX_CONTEXT_CHARS` | `240000` | How much goes into the prompt (about 4 characters per token); the rest is sent as an outline |
| `DOCS_MAX_SYMBOLS` | `300` | At most this many undocumented functions and classes get an AI description |
| `DOCS_DB_PATH` | `data/docs.db` | Local storage |

Cost estimates use the prices in `PRICES` in `app/config.py` (November 2026). Models missing there show "cost unknown".

---

## Tests

The tests use scripted model responses and a fake GitHub, so they run offline with no API key.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover reading zips safely (zip slip, symlinks, a header that lies about its size, secret files, limits), secret patterns, GitHub links and downloads (redirects, size limits, errors), facts on both samples and on Flask, factory apps, ES modules, pyproject and Poetry, the context budget, the request and every stop reason, rendering (unknown IDs, docstrings first, tables, API pages, link rewriting, a reproducible zip), every check in both directions (commands that can't work and commands that can), the pipeline (injection caught, edits re-checked, regenerate, retry, GitHub, uploads), and the HTTP endpoints.

`tests/test_sdk_contract.py` goes one step further: it runs the real Anthropic SDK with only the network replaced by a local stub. That checks the exact JSON the SDK sends (the structured output schema, the repository block, the cache marker on regenerates, streaming, the fallbacks header) and that a streamed Claude-shaped response, a refusal and API errors are handled correctly. It can't prove the live API accepts the request or how good the docs are, so document a few real repositories with your own key before you rely on it.

---

## What this MVP leaves out

The full design is in the blueprint docs. This MVP deliberately skips:

| Left out | Where it's designed |
|---|---|
| Login, organizations, plans | [01-product.md](../01-product.md), [04-data-model.md](../04-data-model.md) |
| Private repositories through a GitHub App | [02-architecture.md](../02-architecture.md), [06-deployment.md](../06-deployment.md) |
| Pull requests instead of a zip | [05-api.md](../05-api.md#export) |
| Drift checks on every push and incremental updates | [03-agents.md](../03-agents.md#incremental-updates-production), [07-cost.md](../07-cost.md#cost-per-developer-per-month) |
| Languages other than Python and JavaScript/TypeScript (tree-sitter) | [08-roadmap.md](../08-roadmap.md) |
| A hosted docs site preview | [06-deployment.md](../06-deployment.md#option-b-aws) |
| Run history, edit history, usage per call, snapshots in object storage | [04-data-model.md](../04-data-model.md) |
| An eval set and scoring script | [09-risks-evals.md](../09-risks-evals.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
