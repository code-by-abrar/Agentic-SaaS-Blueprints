# 7. Cost

> These are **estimates** with stated assumptions, using list prices from November 2026. Prices change; check the current pricing pages and measure your own traffic before you set prices. See the [Disclaimer](../../DISCLAIMER.md).

## LLM cost per review

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Typical pull request | ~300 changed lines in 5 files | A common median for active teams; yours may differ a lot |
| Input per review | 10,000 tokens | System prompt and schema (~1,000) + the numbered diff with context lines (~6,000) + extra file context (~3,000) |
| Output per review (incl. thinking) | 5,000 tokens | `high` effort: careful reasoning plus 3–6 comments in JSON |
| Prompt caching | not counted | The stable prefix is small next to the diff; see below |

### Prices used (per million tokens)

| Model | Input | Cache read | Output |
|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4.00 | $0.20 | $20.00 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2.00 | $0.10 | $10.00 |
| Claude Haiku 5.5 (`claude-haiku-5-5`, prompts up to 100K tokens) | $0.10 | — | $0.50 |

### Result

| Model | Input | Output | **Per review** | **Per 1,000 reviews** |
|---|---|---|---|---|
| Opus 5.5 | 10,000 × $4 = $0.04 | 5,000 × $20 = $0.10 | **≈ $0.14** | **≈ $140** |
| Sonnet 5.5 | 10,000 × $2 = $0.02 | 5,000 × $10 = $0.05 | **≈ $0.07** | **≈ $70** |
| Haiku 5.5 | 10,000 × $0.10 = $0.001 | 5,000 × $0.50 = $0.0025 | **≈ $0.004** | **≈ $4** |

(Token counts × price per million tokens.)

**Output is about 70% of the Opus cost.** Effort is the biggest lever: thinking tokens are billed as output.

### Per pull request

A pull request usually gets more than one review: the first one, then re-reviews after new commits. With incremental re-review ([02-architecture.md](02-architecture.md#incremental-re-review)) a re-review covers only the new changes, so assume each one costs about 40% of a full review.

| | Reviews | Opus 5.5 cost |
|---|---|---|
| First review | 1 × $0.14 | $0.14 |
| Two incremental re-reviews | 2 × $0.056 | $0.11 |
| **Per pull request** | | **≈ $0.25** |

Without incremental re-review (full review on every push) the same pull request costs about $0.42.

### Very large pull requests

Cost grows with diff size. A 3,000-line refactor might be 80,000 input and 15,000 output tokens: about $0.32 + $0.30 = **$0.62** for one Opus review. That is why the service skips lockfiles and generated files, enforces a maximum diff size, and tells the user when a pull request is too big to review well.

## Per seat

| Team | Pull requests per month | LLM cost per month (Opus 5.5) | Per developer |
|---|---|---|---|
| 5 developers, 3 PRs each per week | ~65 | ≈ $16 | ≈ $3.30 |
| 20 developers, 4 PRs each per week | ~350 | ≈ $87 | ≈ $4.40 |
| 100 developers, 4 PRs each per week | ~1,730 | ≈ $430 | ≈ $4.30 |

At $10–15 per developer per month ([01-product.md](01-product.md#monetization)), LLM cost is about 25–45% of revenue, before infrastructure and support. Track it per organization: one team with huge generated diffs can be much more expensive than average.

## Which model?

Start with `claude-opus-5-5` at `high` effort and build the seeded-bug eval set ([09-risks-evals.md](09-risks-evals.md)). Then test cheaper settings on the same set:

| Option | When it can make sense | Watch out for |
|---|---|---|
| Opus 5.5 at `medium` effort | Most repositories; often close in quality | Subtle concurrency and security bugs |
| Sonnet 5.5 | High-volume plans, small pull requests | Re-check precision and line accuracy |
| Haiku 5.5 as a pre-filter | Skip trivial PRs (docs only, version bumps) before the main review | No server-side refusal fallback on Haiku |
| Opus at `xhigh` for `security`-labelled repos | Where a missed bug is expensive | Cost and latency |

Judge by **cost per accepted comment**, not cost per review: a cheap model that posts weak comments costs you in developer attention, which is worth more than tokens.

## Prompt caching

Caching pays off when the same long prefix is sent again within the cache lifetime. For a review bot:

- The system prompt and schema are only about 1,000 tokens, and short prefixes may be below the model's minimum cacheable length. Caching them alone saves little.
- **It pays when the prefix is long and repeats**: a large `REVIEW_GUIDELINES.md` plus repository settings, sent for every review in that repository; or full-file context reused by a verifier pass on the same pull request.
- Put stable content first (system prompt → guidelines → settings), then the pull request. Check `usage.cache_read_input_tokens` to see whether it works.
- Don't cache one-off content: writing to the cache costs more than normal input.

## Infrastructure cost per month

| Setup | Monthly | Good for |
|---|---|---|
| Option 0: GitHub Actions | $0 extra on public repositories; a few minutes of CI per PR on private ones | One team |
| Option A: one VPS + backups | ~$15–40 | Pilot SaaS |
| Option B: AWS (Fargate api + workers, RDS, SQS, ALB, NAT, logs) | ~$150–300 | Paying customers |

## Example month

A SaaS with **40 organizations, 400 active developers** in total, on Opus 5.5, hosted on AWS:

| Item | Cost |
|---|---|
| ~6,900 pull requests × $0.25 | ≈ $1,725 |
| AWS (Option B) | ≈ $250 |
| **Total** | **≈ $1,975 / month**, ≈ $4.90 per active developer |

At $12 per active developer that's $4,800 of revenue, so about 59% gross margin before support and payment fees. Moving most repositories to `medium` effort, if evals allow, is the fastest way up.

## How to bring cost down

| Lever | Effect | Effort |
|---|---|---|
| Skip lockfiles, generated and vendored paths | Less input, and fewer useless comments | Low |
| **Incremental re-review** (only new commits, full PR as context) | Biggest saving on busy pull requests | Medium |
| Lower effort per repository where evals hold | Fewer thinking (output) tokens | Low |
| Don't review drafts by default; review on "ready for review" | Fewer reviews | Low |
| Cancel queued reviews when a newer commit arrives | No paying for stale commits | Low |
| Haiku pre-filter for trivial pull requests | Skips full reviews of docs-only changes | Medium |
| **Batch API** for non-urgent jobs (nightly whole-repository scans) | 50% cheaper | Medium |

## Measure it

- Store tokens per model call with the model that served it ([04-data-model.md](04-data-model.md#usage-and-webhooks)).
- Show cost per pull request and per accepted comment in the dashboard, per repository.
- Alert when an organization's daily cost jumps (a bot pushing huge generated diffs, a loop of `/review` commands).
- The MVP prints input and output tokens for each review (web page and CLI).
