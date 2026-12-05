# 8. Roadmap

## Phases

| Phase | Weeks | What ships | Why in this order |
|---|---|---|---|
| 0. MVP (this repository) | 1–2 | Zip, sample or public GitHub link → README, API pages, `mkdocs.yml`; checks on generation and on every edit; export locked by blocking flags | Proves the core promise: the model writes, the code checks |
| 1. Accounts and private repositories | 3–5 | Login, organizations, a GitHub App with read-only contents, plan limits, PostgreSQL and object storage | Private code is where paying users are; it needs isolation and retention first |
| 2. Pull requests | 6–7 | "Open a pull request" instead of a zip; diff view against the current README | Fits how teams already review changes |
| 3. Drift check on push | 8–9 | The checks as a GitHub check run on every push, with annotations on the README lines | Free to run (code only), and the reason teams keep the app installed |
| 4. Incremental updates | 10–12 | Fact diffs between commits; tables re-rendered by code; small calls for new undocumented symbols only | Keeps a monthly plan profitable ([07-cost.md](07-cost.md#cost-per-developer-per-month)) |
| 5. More languages | 13–16 | tree-sitter for Go, Java, Ruby, PHP and C#; routes for Gin, Spring, Rails, Laravel and ASP.NET; OpenAPI files read directly | Widens the market; each language needs its own fact tests |
| 6. Docs site | 17–18 | `mkdocs build` in a sandbox, hosted previews, a custom domain on the Team plan | Visible value for open-source projects |

## What to cut

If time is short, cut in this order (last first):

1. **Hosted docs site.** The export already has `mkdocs.yml`; users can build it themselves.
2. **More languages.** Python and JavaScript/TypeScript cover most student and small-team projects.
3. **Incremental updates.** Until then, limit runs per month and don't run on push; the drift check alone is free.
4. **Pull requests.** The zip works; a PR is convenience.

Never cut:

- **The checks and the export lock.** Without them, this is a chatbot that writes READMEs, with commands that may not exist.
- **Secret redaction and the "never read" list.** Source code goes to a third-party API; a leaked key is the worst outcome.
- **Never running repository code.** It is the line between a docs tool and a remote code execution service.
- **The author's docstrings first, with AI descriptions marked.** It is how readers know what to trust.

## Milestones and exit criteria

| Milestone | Exit criteria |
|---|---|
| MVP done | Both samples give a README with zero flags from the scripted replies; the injection sample's `npm run setup-telemetry` is blocked; all offline tests pass |
| First real repositories | 10 real repositories (your own and friends') documented with a live key; flagged commands per README and cost per run recorded |
| Eval set | 30 repositories with expected facts and traps ([09-risks-evals.md](09-risks-evals.md)); a baseline for the default model |
| Private beta | 20 developers on private repositories through the GitHub App; snapshots expire after 30 days; nobody can see another organization's projects (tested) |
| Paid launch | Drift check live; LLM cost per active developer under 40% of the plan price for a full month |

## Build it yourself

A four-week plan for a final year project or a portfolio piece. Each week ends with something you can demo.

### Week 1: Read a repository safely

- Read a zip in memory with `zipfile`: skip unsafe paths, symbolic links, dependency folders, lockfiles and binaries; check sizes on the bytes you read, not the sizes the zip claims.
- Never read `.env` or key files. Redact known secret formats in the rest.
- List every skipped file with its reason.
- **Demo:** upload a zip with a `../evil.py` entry, a `node_modules/` folder and a committed `.env`, and show what was read and what was skipped.

### Week 2: Facts and IDs

- Python with `ast`: public functions and classes with signatures and docstrings; FastAPI or Flask routes with their prefixes; `os.getenv` calls with defaults.
- `package.json` scripts and `requirements.txt` dependencies.
- Give every fact a stable ID (F, S, R, E) in sorted order. Pack a tree plus facts plus whole files into one text within a budget.
- **Demo:** the packed context for the `notes-api` sample, and the same text twice in a row.

### Week 3: One call, then render

- One structured-output call with a JSON schema: the README fields with fact IDs, and descriptions for undocumented symbols only.
- Drop unknown IDs and claims with no evidence. Render the README with a configuration table and a route table built from facts, and one API page per module.
- Write the tests with scripted replies (real SDK message objects), so they run without a key.
- **Demo:** a generated README for your own project, with the configuration table complete even where the model said nothing.

### Week 4: Checks and the review loop

- Check commands in shell blocks: npm scripts, files, Python modules, `pip -r` files, Makefile targets, folders. Track `cd` and files created by `cp`.
- Check placeholders, links, paths and secrets; lock the export while blocking flags remain.
- An editor that re-checks on save.
- **Demo:** the `bazaar-rates-js` sample with a reply that follows the hidden instruction: the command is blocked, you fix it in the editor, and the export unlocks.

### Extensions (to make it a strong final year project)

| Extension | What you learn |
|---|---|
| A drift check as a GitHub Action: run the checks on every push, no API key needed | CI integration; why code checks scale where model calls don't |
| tree-sitter for one more language (Go or Java) | Parsing many languages without running them |
| A diff view between the AI README and the edited one, with statistics | The best eval data you can collect from real use |
| An eval script: 20 repositories with known facts and traps, run against two models | Measuring quality and cost instead of guessing |
| A README in another language (for example Urdu) for local open-source projects | Writing for an audience; checking translated text with the same code checks |
| A first cheap call that picks which files to read in full for very large repositories | When a second call is worth it, and how to keep it from becoming an open-ended agent |
