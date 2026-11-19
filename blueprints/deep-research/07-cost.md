# 7. Cost

> These are **estimates** with stated assumptions, using list prices from November 2026 ([Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Prices change, and research jobs vary a lot from question to question. Measure your own: the MVP shows the estimated cost of every report. See the [Disclaimer](../../DISCLAIMER.md).

## The short version

- A default report (4 sub-questions, up to 5 searches and 5 page reads each) costs **roughly $1 to $4** on Claude Opus 5.5. The worked example below lands at about **$3**.
- **Reading is expensive, searching is cheap.** Searches are about 5% of the cost. Page text that researchers read (and re-read at every step of their tool loop) is most of it.
- The levers that matter most: how many pages are read, how big they may be, how many sub-questions, and which model the researchers use.

## Where the tokens go

A researcher's server-side tool loop works step by step: search, read results, decide, fetch a page, read it, decide again. At each step the model reads the whole conversation so far, and the API counts search results and fetched pages as input tokens at every step they are present. So input tokens grow with the number of steps *and* the amount of page text, which is why the page-size cap (`max_content_tokens`) and the read limit matter so much. The `_20260209` tool versions let Claude filter results with code before they enter its context, which cuts this down.

## LLM cost per report

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Sub-questions (researchers) | 4 | Default `DR_MAX_SUBQUESTIONS` |
| Searches per researcher | 4 | Budget is 5; most stop earlier |
| Pages read per researcher | 4 | Budget is 5, each capped at 15,000 tokens |
| **Input tokens per researcher** | **150,000** | Search results + page text, re-read across ~10 tool-loop steps, after dynamic filtering. The most uncertain number here: measure it |
| Output tokens per researcher (incl. thinking) | 4,000 | Queries, reasoning at `medium` effort, the findings JSON |
| Planner | 1,000 in / 1,500 out | Short prompt; thinking at `medium` |
| Writer | 6,000 in / 6,000 out | ~25 short quotes in; a 1,000-word report plus thinking at `high` |

### Prices used

| Item | Price |
|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4 / million input tokens, $20 / million output tokens |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2 input, $10 output |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 input / $0.50 output up to 100K-token prompts; $0.50 / $2.50 above |
| Web search | $10 per 1,000 searches |
| Web fetch | No extra fee, only the tokens of the fetched content |

Cache reads cost 5% of the input price on Opus 5.5 and Sonnet 5.5. The example assumes no cache savings inside the researcher's loop, so real costs are often lower.

### Result (all roles on Opus 5.5)

| Part | Arithmetic | Cost |
|---|---|---|
| Planner | 1,000 × $4/M + 1,500 × $20/M | $0.03 |
| One researcher | 150,000 × $4/M = $0.60 · 4,000 × $20/M = $0.08 · 4 searches × $0.01 = $0.04 | $0.72 |
| Four researchers | 4 × $0.72 | $2.88 |
| Writer | 6,000 × $4/M + 6,000 × $20/M | $0.14 |
| **Report** | | **≈ $3.05** |

Researchers are about 95% of the cost; the planner and writer together are about 5%, so spend your optimisation effort on the researchers.

### Which model for the researchers?

Keep the planner and writer on Opus 5.5 (they are cheap and quality-critical) and try cheaper researchers on your eval set:

| Researchers on | Per researcher | Report (4 researchers + Opus planner and writer) | Watch out for |
|---|---|---|---|
| Opus 5.5 at `medium` (default) | $0.72 | ≈ $3.05 | — |
| Opus 5.5 at `low` | less output and fewer steps; measure | ≈ $2–2.50 (estimate) | Fewer, shallower searches |
| Sonnet 5.5 at `medium` | 150k × $2/M + 4k × $10/M + $0.04 = $0.38 | ≈ $1.70 | Re-check the evidence drop rate and source quality |
| Haiku 5.5 | 150k × $0.50/M (long prompt) + 4k × $2.50/M + $0.04 = $0.13 | ≈ $0.70 | Gets the basic web tool versions (no dynamic filtering), so input tokens rise; weaker source judgement; no server-side refusal fallback |

Set `DR_WORKER_MODEL` to try one. Judge by **cost per good report** (citation accuracy and coverage on your eval set, [09-risks-evals.md](09-risks-evals.md)), not cost per call: a cheaper researcher that returns weak or dropped findings makes the writer's job impossible.

## Infrastructure cost per month

| Setup | Monthly | Good for |
|---|---|---|
| MVP on your laptop | $0 | Learning, demos |
| Option A: one VPS (2 vCPU / 4 GB) + backups + object storage | ~$20–50 | Pilot, a few teams |
| Option B: AWS small (Fargate api + workers, RDS, Redis, SQS, ALB, NAT, S3, CloudFront) | ~$180–350 | Paying teams, high availability |

Infrastructure is small next to API spend for this product. Storage of page snapshots and transcripts is the item that grows; lifecycle rules keep it in check.

## Example month

A team of 10 analysts making **300 reports a month** on the default settings, hosted on one VPS:

| Item | Cost |
|---|---|
| LLM + search: 300 × $3.05 | ≈ $915 |
| VPS, backups, object storage | ≈ $40 |
| **Total** | **≈ $955 / month**, ≈ $3.20 per report |

If a report saves an analyst two hours of searching and reading, compare $3.20 with two hours of their time. That comparison is the core of your pricing; a price of $10 to $15 per report, or a plan with a report quota, leaves room for heavier reports and support costs.

## How to bring cost down

| Lever | Effect | Effort |
|---|---|---|
| **Lower `DR_MAX_PAGE_TOKENS`** (e.g. 15k → 8k) | Page text is the biggest input; most useful facts are near the top of a page | Low |
| **Fewer page reads** (`DR_MAX_FETCHES_PER_TASK`) and a prompt that reads only the most promising pages | Fewer, cheaper steps | Low |
| **Fewer sub-questions** for narrow questions (a "quick" mode with 1–2) | Cost scales almost linearly with researchers | Low |
| Use the `_20260209` web tools (default on supported models) | Dynamic filtering trims results before they enter the context | Already on |
| Lower researcher effort to `low` | Fewer thinking tokens and steps | Low |
| Cheaper researcher model, **only after evals** | Large (see the table above) | Medium |
| Reuse evidence for follow-up questions instead of researching again | A follow-up can skip most searching | Medium |
| Cache page snapshots per team for a few days; skip re-reading a page another job just read | Fewer fetch tokens for popular topics | Medium–high |
| Plan approval (already in the design) | Stops spending on a misunderstood question | Already on |

Check caching works where it should: on a researcher's second call (after `pause_turn` or the nudge), `usage.cache_read_input_tokens` should be well above zero.

## Measure it

- The MVP records tokens, cache reads and writes, web searches and fetches for every call and shows the estimated cost under each report (prices in [`mvp/app/config.py`](mvp/app/config.py); models without a known price show "cost unknown").
- In production, store one row per model call ([04-data-model.md](04-data-model.md)) with role, model, tokens, searches and cost, so you can see cost per role and per team.
- Show the running cost during a job, and stop starting new researchers when the job's budget is reached.
- Alert on cost per report rising more than 20% after a prompt, model or settings change.
