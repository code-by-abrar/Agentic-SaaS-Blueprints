# 5. API

The full product has three surfaces:

| Surface | Who calls it | Auth |
|---|---|---|
| **Webhook endpoint** | GitHub | HMAC signature with the App's webhook secret |
| **Calls to GitHub** | The review workers | Installation access token (expires after one hour) |
| **Dashboard API** | The web dashboard | Session from "Sign in with GitHub" |

## Webhooks from GitHub

One endpoint receives every event the App subscribes to:

```text
POST /webhooks/github
X-GitHub-Event: pull_request
X-GitHub-Delivery: 72d3162e-cc78-11e3-81ab-4c9367dc0958
X-Hub-Signature-256: sha256=<hex HMAC of the raw body>
```

| Event | Actions used | What the service does |
|---|---|---|
| `pull_request` | `opened`, `reopened`, `synchronize`, `ready_for_review` | Queue a review of the new head commit (skip drafts unless the repository opts in) |
| `pull_request` | `closed` | Cancel queued jobs for it |
| `issue_comment` | `created` with body `/review` on a pull request | Queue a fresh full review (only for users with write access to the repository) |
| `pull_request_review_thread` | `resolved` | Record feedback on the bot's comment in that thread |
| `installation`, `installation_repositories` | `created`, `deleted`, `added`, `removed` | Create or remove installations and repositories |

Reactions (👍 / 👎) on review comments don't send webhooks. Read them with the reactions API when a pull request closes, or on a schedule.

### Handling a delivery

```python
@app.post("/webhooks/github", status_code=202)
async def github_webhook(request: Request):
    body = await request.body()
    expected = "sha256=" + hmac.new(WEBHOOK_SECRET, body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(401, "bad signature")

    delivery_id = request.headers["X-GitHub-Delivery"]
    if not db.record_delivery_once(delivery_id):      # INSERT ... ON CONFLICT DO NOTHING
        return {"status": "duplicate"}

    event = request.headers["X-GitHub-Event"]
    enqueue(event, json.loads(body))                   # all real work happens in a worker
    return {"status": "queued"}
```

Rules:

- **Verify the signature on the raw bytes**, before parsing JSON, with a constant-time comparison.
- **Answer fast.** GitHub expects a response within 10 seconds; queue and return.
- **Expect duplicates and gaps.** Deliveries can repeat, and can fail. The delivery ID removes duplicates; a periodic job can re-check open pull requests whose head commit has no review run.

## Calls to GitHub

| Step | Endpoint |
|---|---|
| Get an installation token | `POST /app/installations/{installation_id}/access_tokens` (authenticated with a JWT signed by the App's private key) |
| Get the diff | `GET /repos/{owner}/{repo}/pulls/{pull_number}` with header `Accept: application/vnd.github.diff` |
| List changed files (paginated, with per-file patches) | `GET /repos/{owner}/{repo}/pulls/{pull_number}/files` |
| Changes since the last reviewed commit | `GET /repos/{owner}/{repo}/compare/{last_sha}...{head_sha}` |
| File content at the head commit | `GET /repos/{owner}/{repo}/contents/{path}?ref={head_sha}` |
| Post the review | `POST /repos/{owner}/{repo}/pulls/{pull_number}/reviews` |
| Status check | `POST /repos/{owner}/{repo}/check-runs`, then `PATCH` it when done |

### Posting a review

All comments go in **one** review, so the author gets one notification instead of twenty:

```json
POST /repos/acme/shop/pulls/42/reviews
{
  "commit_id": "6dcb09b5b57875f334f61aebed695e2e4193db5e",
  "event": "REQUEST_CHANGES",
  "body": "**Code Review Bot**: changes requested · 3 comments\n\nAdds billing and changes the user lookup. The new query is built from user input (SQL injection) and failed charges are reported as successful.",
  "comments": [
    {
      "path": "app/users.py",
      "line": 14,
      "side": "RIGHT",
      "body": "**high · security**: SQL query built from user input\n\n`email` comes from the request and is formatted straight into the SQL string, so a crafted email can read or change any row. Pass it as a parameter.\n\n```suggestion\n    row = db.execute(\"SELECT id, name, plan FROM users WHERE email = ?\", (email,)).fetchone()\n```"
    }
  ]
}
```

- `event` is `REQUEST_CHANGES` when the verdict is `changes_requested`, otherwise `COMMENT`. The code never sends `APPROVE`.
- `commit_id` is the head commit that was reviewed. If the branch moved on while the review ran, the comments still belong to that commit; where the lines have changed since, GitHub shows them as outdated. Usually a newer review job is already queued by then.
- `line` with `side: "RIGHT"` is the new-file line number, the same number the diff reader shows the model.
- A ```` ```suggestion ```` block becomes a one-click "Commit suggestion" button. Only use it when `suggestion` replaces exactly the commented line; otherwise show the code in a normal code block.
- If posting fails with `422` (usually a line that isn't part of the diff any more), retry once without the failing comments and list them in the review body.

## Dashboard API

All routes need a signed-in user, and are scoped to the installations that user belongs to.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/installations` | Installations the user can see |
| `GET` | `/api/installations/{id}/repositories` | Repositories with on/off state and last review |
| `GET` / `PUT` | `/api/repositories/{id}/settings` | Model, effort, threshold, limit, ignore paths (admins only for `PUT`) |
| `GET` / `DELETE` | `/api/repositories/{id}/suppressions/{rule_id}` | See and remove learned suppression rules |
| `GET` | `/api/repositories/{id}/reviews?cursor=` | Review history, newest first |
| `GET` | `/api/reviews/{run_id}` | One review run with comments and feedback |
| `POST` | `/api/reviews/{run_id}/retry` | Re-run a failed review |
| `GET` | `/api/installations/{id}/usage?month=2026-11` | Tokens and cost per repository |

### Errors

```json
{ "error": { "code": "not_found", "message": "Unknown review run" } }
```

| Status | When |
|---|---|
| `401` | Not signed in |
| `403` | Signed in, but not a member (or not an admin for settings changes) |
| `404` | Unknown ID, or an ID from another installation (don't reveal which) |
| `422` | Invalid settings value |
| `429` | Too many requests from this user |

## OpenAPI excerpt

```yaml
paths:
  /api/repositories/{id}/settings:
    put:
      summary: Update review settings for one repository
      security: [{ session: [] }]
      parameters:
        - { name: id, in: path, required: true, schema: { type: integer } }
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              properties:
                model: { type: string, example: claude-opus-5-5 }
                effort: { type: string, enum: [low, medium, high, xhigh, max] }
                min_severity: { type: string, enum: [high, medium, low] }
                max_comments: { type: integer, minimum: 1, maximum: 100 }
                ignore_paths: { type: array, items: { type: string }, example: ["vendor/**", "**/*.generated.ts"] }
      responses:
        "200": { description: Settings saved }
        "403": { description: Not an admin of this installation }
        "422": { description: Invalid value }
```

## MVP endpoints

The MVP has no GitHub integration and no login. It exposes:

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/reviews` | Body `{"title": "...", "diff": "..."}`. Runs a review, saves it, returns verdict, summary, comments, filter counts, usage and the parsed diff (`201`) |
| `GET` | `/api/reviews` | Saved reviews, newest first |
| `GET` | `/api/reviews/{id}` | One saved review, with the redacted diff parsed for display |
| `GET` | `/api/samples` | Names of the sample diffs |
| `GET` | `/api/samples/{name}` | One sample diff as plain text |
| `GET` | `/health` | Status, model and effort |
| `GET` | `/` | The review page |

Errors: `413` diff too large (`CR_MAX_DIFF_CHARS`), `422` not a diff / declined by Claude / invalid input, `502` Claude API error or cut-off reply, `503` rate limited, `500` missing or invalid API key.
