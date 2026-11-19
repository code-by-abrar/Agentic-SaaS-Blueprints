# 8. Roadmap

## Phases

| Phase | Goal | What ships | Rough time (solo) |
|---|---|---|---|
| **0. MVP** | Prove the review is useful | Diff reader, secret scan, one reviewer call, comment filter, CLI and web page ([`mvp/`](mvp/)) | 1 week |
| **1. Your own team** | Use it every day | GitHub Actions workflow (Option 0), line comments posted with `GITHUB_TOKEN`, a first eval set | 1–2 weeks |
| **2. GitHub App** | Install on any repository | Webhooks, queue and workers, installation tokens, one review per head commit, status check | 2–3 weeks |
| **3. SaaS** | Paying teams | Sign in with GitHub, dashboard, settings per repository, billing, usage limits | 3–4 weeks |
| **4. Quality** | Fewer false positives, more real bugs | File context, `REVIEW_GUIDELINES.md`, incremental re-review, feedback learning, verifier pass | ongoing |
| **5. Enterprise** | Strict teams | Self-hosted version, SSO, audit log, data retention controls, GitLab and Bitbucket | later |

## What to cut

When time is short, cut in this order (last = keep longest):

1. GitLab and Bitbucket. GitHub first; most small teams are there.
2. The verifier pass. Add it when evals say precision is the bottleneck.
3. Feedback learning. A manual ignore list in settings covers most of it at first.
4. Related-file context (callers, tests). The changed files themselves are enough to start.
5. The dashboard's charts. A table of reviews and a cost number are enough.

Never cut: the diff reader's line numbering and the comment filter, the no-approve rule, secret redaction, webhook signature checks, and the eval set.

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | Catches the planted bugs in the three sample diffs; comments land on the right lines; no comments on the clean refactor beyond `low` |
| Own team | Two weeks of daily use; acceptance rate measured; the team doesn't want it turned off |
| GitHub App | Installs in under 2 minutes; a review appears within 5 minutes of a push; duplicate webhooks never cause duplicate reviews |
| SaaS | Three outside teams use it for a month; cost per PR known per plan |
| Quality | Precision ≥ 80% and recall ≥ 60% on the seeded-bug set, and both tracked on every prompt or model change |

## Build it yourself

A 4-week plan for one developer. Each week ends with something you can show.

### Week 1: Diff reader and CLI

- Write a unified diff parser: files, hunks, old and new line numbers. Test it on real `git diff` output, renames, new and deleted files, binaries and "No newline at end of file".
- Render the numbered view and compute commentable lines per file.
- Add the skip rules (lockfiles, minified, binary, deleted) and the regex secret scan with redaction.
- **Demo:** `git diff | python -m yourbot` prints the numbered diff and any secrets found, no AI yet.

### Week 2: The reviewer

- Write the system prompt and the JSON schema; call Claude with structured output and streaming.
- Validate the reply, then the comment filter: valid lines, duplicates, threshold, limit. Decide the verdict in code.
- Handle `refusal`, `max_tokens` and API errors with clear messages.
- Tests with recorded responses, plus one contract test that runs the real SDK against a stubbed transport.
- **Demo:** the CLI prints comments for your own recent commits; exit code `1` on `high`.

### Week 3: GitHub integration

- Create a GitHub App (pull requests read/write, checks read/write, contents read).
- Webhook endpoint with signature check and delivery-ID dedupe; a Redis queue and one worker.
- Fetch the diff with an installation token; post one review with line comments and suggestions; create a check run.
- **Demo:** open a pull request on a test repository and watch the review arrive.

### Week 4: Quality and polish

- Add full-file context and `REVIEW_GUIDELINES.md` (read from the base branch).
- Build a 20-case seeded-bug eval set ([09-risks-evals.md](09-risks-evals.md)) and a script that reports precision, recall and line accuracy.
- A small dashboard: reviews per repository, comments, tokens, cost.
- Deploy to one VPS with HTTPS (Option A in [06-deployment.md](06-deployment.md)).
- **Demo:** the eval report before and after one prompt change.

### Extensions (to make it a strong final year project)

1. **Incremental re-review**: review only new commits, never repeat a comment on an unchanged line.
2. **Verifier pass**: a second call that checks each proposed comment; measure the precision gain against the extra cost.
3. **Linter fusion**: run `ruff`, `eslint` or `semgrep` first, give their findings to the reviewer as context, and stop it repeating them.
4. **Learning from 👎**: turn repeated negative feedback into per-repository suppression rules an admin can see and delete.
5. **Language packs**: deep rules for one framework (for example Django security checks or React hook rules) with their own eval cases.
