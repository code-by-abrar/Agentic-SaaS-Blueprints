# 7. Cost

> These are **estimates** with stated assumptions, using Claude list prices from November 2026 ([Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Prices change, job posts and profiles vary in length, and thinking tokens vary from call to call. Measure your own: the MVP shows the tokens and estimated cost of every job. See the [Disclaimer](../../DISCLAIMER.md).

## The short version

- **Analysing one job post and drafting the proposal costs about $0.07** on Claude Opus 5.5, with a realistic range of **$0.04 to $0.11**. On Sonnet 5.5 it is about half.
- **A follow-up draft costs about $0.014** on Opus 5.5.
- **Output is about 80% of the cost**, mostly thinking tokens. Prompt caching helps a little (about 15% per post when you read several posts in a row); the effort level and the model help more.
- The MVP design (a full Opus analysis of every post) costs an active freelancer about **$5.80 a month**, too much for a $5 plan. A cheap **triage** of every post on Haiku 5.5, with the full analysis only for the posts the freelancer applies to, brings that to **$1.10–2.15** ([How to bring cost down](#how-to-bring-cost-down)).

## LLM cost per job post

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Cached prompt prefix (instructions, output format, profile) | 3,000 tokens | Instructions about 1,000 tokens; the output schema adds some; a profile with 8–10 portfolio items about 1,200. The sample profile is smaller |
| Job post and details (not cached) | 700 tokens | A post of 300–500 words plus platform, time zone and date. Long posts with attachments pasted in can be 3× this |
| Output tokens (including thinking) | 3,000 | About 1,000 tokens of analysis JSON (requirements, quotes, flags, a 1,500-character proposal) and about 2,000 of adaptive thinking at `medium` effort. The most uncertain number: measure it |
| Cache hits | 75% of posts | Freelancers read posts in sittings; a post analysed within 5 minutes of the previous one reads the prefix from the cache |

### Prices used

Per million tokens. Cache writes are the 5-minute price (1.25× input).

| Model | Input | Cache write | Cache read | Output |
|---|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4.00 | $5.00 | $0.20 | $20.00 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2.00 | $2.50 | $0.10 | $10.00 |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 | $0.125 | $0.01 | $0.50 (prompts up to 100K tokens) |

### Result

| Model | No caching | First post (cache write) | Later posts (cache read) | Average at 75% hits |
|---|---|---|---|---|
| Opus 5.5 | 3,700 × $4/M = $0.0148 · 3,000 × $20/M = $0.060 → **$0.075** | $0.015 + $0.0028 + $0.060 → **$0.078** | $0.0006 + $0.0028 + $0.060 → **$0.063** | **$0.067** |
| Sonnet 5.5 | **$0.037** | **$0.039** | **$0.032** | **$0.0335** |
| Haiku 5.5 | **$0.0019** | **$0.0019** | **$0.0016** | **$0.0017** |

The range: a short post with little thinking (400 input, 2,000 output, cache hit) is about $0.04 on Opus; a long post with more thinking (1,200 input, 4,500 output, cache write) about $0.11.

### Follow-up drafts

About 1,000 input tokens (the short prompt, the job summary and the sent proposal) and 500 output tokens at `low` effort. The prompt is too short to cache.

| Model | Cost per follow-up |
|---|---|
| Opus 5.5 | 1,000 × $4/M + 500 × $20/M → **$0.014** |
| Sonnet 5.5 | **$0.007** |
| Haiku 5.5 | **$0.0004** |

## Prompt caching

The system prompt is two blocks: the instructions, then the profile with a `cache_control` breakpoint. Both are the same for every post a freelancer analyses, so the prefix is cached and the post goes after it.

| On Opus 5.5, 3,000-token prefix | Prefix cost |
|---|---|
| Without caching | $0.0120 per post |
| First post (cache write, 1.25×) | $0.0150 (+$0.003) |
| Each later post within 5 minutes (cache read, 0.05×) | $0.0006 (−$0.0114) |

Two posts within 5 minutes already pay back the write. The saving is about 15% of a post's cost, because the output dominates. Things that make it miss:

- **A profile change** creates a new prefix; the next post writes the cache again.
- **The model**: caches are per model. A triage on Haiku and a full analysis on Opus don't share one.
- **More than 5 minutes between posts.** The 1-hour cache (2× write) isn't worth it here; most of the saving is inside a sitting.
- **Anything per-request in the system prompt.** Today's date is in the user message for this reason.

The minimum cacheable prefix on Opus 5.5, Sonnet 5.5 and Haiku 5.5 is 512 tokens, and the instructions alone are longer than that. Check `cache_read_input_tokens` in the usage the MVP shows: if it stays 0 for the second of two posts analysed a minute apart, something in the prefix is changing.

## Cost per freelancer per month

### Assumptions

An active freelancer, per month: **80 posts analysed** (about 4 per working day), **25 proposals sent**, **30 follow-up drafts** (some reminders are done by hand or skipped).

| Design | Calls | Opus 5.5 | Sonnet 5.5 |
|---|---|---|---|
| MVP: full analysis of every post | 80 × full + 30 follow-ups | 80 × $0.067 + 30 × $0.014 → **$5.78** | 80 × $0.0335 + 30 × $0.007 → **$2.89** |
| Triage first: Haiku 5.5 for every post, full analysis only for the 25 sent | 80 × triage + 25 × full + 30 follow-ups | 80 × $0.0007 + 25 × $0.067 + 30 × $0.014 → **$2.15** | 80 × $0.0007 + 25 × $0.0335 + 30 × $0.007 → **$1.10** |

A triage call uses the same prefix and post but asks only for the facts, flags and score, no proposal: about 1,000 output tokens, $0.0007 on Haiku 5.5. The freelancer then presses "Write proposal" for the posts worth it.

## Infrastructure cost per month

| Scale | Active freelancers | Server, database, queue, email | LLM | Total |
|---|---|---|---|---|
| Pilot | 10 | $0 on a laptop, or one $12 server | MVP design on Opus: ~$58 | **~$60–70** |
| Launch | 1,000 | ~$50–150 (one server, or small managed services) | Triage + Sonnet 5.5: ~$1,100 | **~$1,150–1,250** |
| Growth | 10,000 | ~$600 (managed services, two workers, backups) | Triage + Sonnet 5.5: ~$11,000 | **~$11,600** |

Free users cost little: a free plan of 30 triages and 5 full analyses on Sonnet 5.5 costs at most about $0.20 a month per user.

## Example month

1,000 active users on the Pro plan at $5 per month, using the averages above. Payment fees assumed at 4% (local gateways and wallets vary).

| Item | Triage + Sonnet 5.5 | Triage + Opus 5.5 | MVP design on Opus 5.5 |
|---|---|---|---|
| Revenue | $5,000 | $5,000 | $5,000 |
| LLM | −$1,100 | −$2,150 | −$5,780 |
| Infrastructure | −$150 | −$150 | −$150 |
| Payment fees | −$200 | −$200 | −$200 |
| **Gross margin** | **$3,550 (71%)** | **$2,500 (50%)** | **−$1,130 (a loss)** |

The design choice that matters most is not the model; it is **not running the expensive call on posts the freelancer will skip**.

## Which model?

Run your eval set ([09-risks-evals.md](09-risks-evals.md)) before switching. What to watch for:

| Model | Use for | Watch for |
|---|---|---|
| Opus 5.5 at `medium` (default) | Full analysis and proposal | Baseline |
| Opus 5.5 at `low` | Full analysis when cost matters | Fewer thinking tokens; check missed requirements and draft quality |
| Sonnet 5.5 | Full analysis on the Pro plan | Half the price. Check grounding (no invented claims) and red flag recall |
| Haiku 5.5 | Triage: facts, flags and score, no proposal | About 40× cheaper than Opus per post. Check quote accuracy and that scams still come out "avoid" (the code rules help here) |

## How to bring cost down

| Lever | Saving | Trade-off |
|---|---|---|
| Triage every post on Haiku 5.5; full analysis only on request | ~63% for the Opus user in the example ($5.78 → $2.15) | One more click; two prompts to maintain and evaluate |
| Sonnet 5.5 for the full analysis | ~50% of those calls | Check proposal quality on your eval set |
| Effort `low` | Fewer thinking tokens, and output is ~80% of the cost | Check missed requirements |
| Duplicate detection (hash of the post) | 100% of repeated posts | None |
| Prompt caching (already in the MVP) | ~15% per post within a sitting | Breaks when the profile changes |
| Message Batches API for a nightly digest of saved posts | 50% | Results within 24 hours: fine for a digest, not for "analyse now" |
| Shorter proposals (`FREELANCE_MAX_PROPOSAL_CHARS`) | Some output tokens | Many clients prefer short proposals anyway |
| Plan limits on full analyses | Caps cost per user | Must be generous enough to be useful |

## Measure it

- The MVP shows tokens and the estimated cost of every job, summed over the analysis and its follow-ups, from the `usage` the API returns. Cost is priced by the model that actually answered, which matters when a server-side fallback handled a request.
- Analyse two posts a minute apart and check that the second has `cache_read_input_tokens` greater than 0.
- In production, log input, output and cache tokens per call with the call kind (`triage`, `full`, `follow_up`), and track **LLM cost per active user per month** against the plan price. That number, not cost per request, tells you whether a plan is profitable.
