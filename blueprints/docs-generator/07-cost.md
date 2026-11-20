# 7. Cost

> These are **estimates** with stated assumptions, using Claude list prices from November 2026 ([Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Prices change, repositories vary a lot in size, and thinking tokens vary from call to call. Measure your own: the MVP shows the tokens and estimated cost of every project. See the [Disclaimer](../../DISCLAIMER.md).

## The short version

- **One run on a typical repository costs about $0.33** on Claude Opus 5.5: about $0.09 for a small one like the samples, and about $0.72 for a large one that fills the context budget. On Sonnet 5.5 it is half.
- **Output is about 60% of the cost** for a typical repository (descriptions plus thinking). The number of functions without docstrings drives it, and `DOCS_MAX_SYMBOLS` caps it.
- **Prompt caching only pays when another request follows within 5 minutes.** A first run is followed by minutes of review, so the MVP doesn't cache it; it caches from the first regenerate on.
- **The design choice that decides the margin is what happens on a push.** A full run on every push costs an active developer about **$16.40 a month** on Opus, more than twice an $8 plan. Code-only drift checks plus small incremental calls bring it to **$3.53** on Opus and **$1.89** on Sonnet ([Cost per developer per month](#cost-per-developer-per-month)).

## LLM cost per run

### Assumptions

| Assumption | Small (the samples) | Typical (50–80 files) | Large (fills the budget) | Why |
|---|---|---|---|---|
| Instructions and schema | 1,500 | 1,500 | 1,500 | The instructions are about 2,800 characters; the output schema about as much again |
| Repository context | 2,500 | 30,000 | 62,000 | The samples pack into 1,600–2,300 tokens. A typical student project or small service is about 120,000 characters. `DOCS_MAX_CONTEXT_CHARS` (240,000 characters) caps the rest at roughly 60,000–70,000 tokens |
| User message (audience, notes, IDs to describe) | 200 | 400 | 1,200 | About 2 tokens per ID |
| Items to describe | 15 | 100 | 400 | Undocumented symbols, modules and routes; capped by `DOCS_MAX_SYMBOLS` (300) and 60 modules |
| Output tokens (including thinking) | 3,500 | 10,000 | 23,000 | About 40 tokens per description, 1,500–2,000 for the README fields, and 2,000–6,000 of adaptive thinking at `medium`. The most uncertain number: measure it |
| **Input total** | **4,200** | **31,900** | **64,700** | |

### Prices used

Per million tokens. Cache writes are the 5-minute price (1.25× input).

| Model | Input | Cache write | Cache read | Output |
|---|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4.00 | $5.00 | $0.20 | $20.00 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2.00 | $2.50 | $0.10 | $10.00 |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 | $0.125 | $0.01 | $0.50 (prompts up to 100K tokens) |

Even a large repository stays under Haiku 5.5's 100K-token threshold, so its higher long-prompt price never applies here.

### Result

| Model | Small | Typical | Large |
|---|---|---|---|
| Opus 5.5 | 4,200 × $4/M = $0.0168 · 3,500 × $20/M = $0.070 → **$0.087** | 31,900 × $4/M = $0.128 · 10,000 × $20/M = $0.200 → **$0.328** | 64,700 × $4/M = $0.259 · 23,000 × $20/M = $0.460 → **$0.719** |
| Sonnet 5.5 | **$0.043** | **$0.164** | **$0.359** |
| Haiku 5.5 | **$0.0022** | **$0.0082** | **$0.018** |

On a typical repository, input is 39% of the Opus cost and output 61%. Compared with most chat-style apps, the input share is high because the whole repository map is in the prompt, which is why the context budget matters.

## Prompt caching

The system prompt is two blocks: the instructions, then the repository. Both stay the same for a repository, so a request that starts within 5 minutes of the last one can read them from the cache.

| On Opus 5.5, typical repository (31,500-token prefix) | Prefix cost |
|---|---|
| Without caching | $0.126 |
| Cache write (1.25×) | $0.158 (+$0.032) |
| Cache read (0.05×) | $0.006 (−$0.120) |

**When does the write pay back?** When the chance of a cache hit is more than $0.032 ÷ $0.120 ≈ **26%**. The catch is timing: a cache entry lives 5 minutes from the **start** of the request that wrote it, and a run takes one to three minutes. So a regenerate must start within about two to four minutes of the first run finishing, before the developer has really read the README. That rarely happens, so caching every first run would add about 10% to most runs for nothing.

What the MVP does instead (`build_system()` in `app/writer.py`):

| Request | Cache marker | Why |
|---|---|---|
| First run | None | Usually followed by minutes of review |
| Regenerate | On the repository block | Someone trying audiences or notes often regenerates again within minutes |
| Later regenerates within 5 minutes | Read from the cache | The prefix costs $0.006 instead of $0.126: a typical regenerate drops from $0.33 to about $0.21 |

The 1-hour cache (2× write, so +$0.126 on this prefix) would cover a longer review, but needs more than one hit per hour per project to pay back. Measure regenerate timing first (below).

Other things that make it miss:

- **The model.** Caches are per model. A regenerate on another model starts cold.
- **A changed repository.** A new snapshot is a new prefix.
- **Anything per-request in the system prompt.** The audience, notes and IDs to describe are in the user message for this reason, and the output schema is the same for every run (changing `output_config.format` would break the cache).

The minimum cacheable prefix on Opus 5.5, Sonnet 5.5 and Haiku 5.5 is 512 tokens, and even the samples are above it.

## Cost per developer per month

### Assumptions

An active developer on the Pro plan, per month: **3 repositories**, **10 full runs** (3 first runs and 7 regenerates) on typical repositories, and **40 pushes** across those repositories with drift checks on. About 30% of pushes add functions or routes without docstrings.

| Design | What runs | Opus 5.5 | Sonnet 5.5 |
|---|---|---|---|
| Full run on every push | 10 runs + 40 full runs on pushes | 50 × $0.328 → **$16.40** | 50 × $0.164 → **$8.20** |
| **Drift check plus incremental updates** (production design) | 10 runs; 40 drift checks (code, free); 12 small calls for new symbols | 10 × $0.328 + 12 × $0.021 → **$3.53** | 10 × $0.164 + 12 × $0.021 → **$1.89** |

A small incremental call sends the instructions, the changed files and the facts (about 8,000 tokens) and asks for 5 descriptions (about 500 output tokens). On Sonnet 5.5 that is 8,000 × $2/M + 500 × $10/M ≈ $0.021. Caching on regenerates is left out to keep the numbers conservative.

## Infrastructure cost per month

| Scale | Active developers | Servers, database, queue, storage | LLM | Total |
|---|---|---|---|---|
| Pilot | 10 | $0 on a laptop, or one $12–24 server | Opus, incremental: ~$35 | **~$40–60** |
| Launch | 1,000 | ~$150–300 (one server or small managed services, a bucket) | Sonnet 5.5, incremental: ~$1,890 | **~$2,050–2,200** |
| Growth | 10,000 | ~$1,200 (managed services, autoscaled workers, backups) | Sonnet 5.5, incremental: ~$18,900 | **~$20,100** |

Snapshot storage is small: a typical snapshot compresses to well under 1 MB and expires after 30 days.

Free users: 3 runs a month on Sonnet 5.5 on a typical repository is at most about $0.49 per user per month; most free users run one or two.

## Example month

1,000 active developers on the Pro plan at $8 per month, using the averages above. Payment fees assumed at 4% (local gateways and wallets vary).

| Item | Incremental + Sonnet 5.5 | Incremental + Opus 5.5 | Full run on every push, Opus 5.5 |
|---|---|---|---|
| Revenue | $8,000 | $8,000 | $8,000 |
| LLM | −$1,890 | −$3,530 | −$16,400 |
| Infrastructure | −$250 | −$250 | −$250 |
| Payment fees | −$320 | −$320 | −$320 |
| **Gross margin** | **$5,540 (69%)** | **$3,900 (49%)** | **−$8,970 (a loss)** |

On Opus, LLM cost is 44% of the plan price, above the 40% target in [01-product.md](01-product.md#success-metrics). Sonnet 5.5 for paid full runs (after an eval) or Opus at `low` effort brings it under.

## Which model?

Run your eval set ([09-risks-evals.md](09-risks-evals.md)) before switching. What to watch for:

| Model | Use for | Watch for |
|---|---|---|
| Opus 5.5 at `medium` (default) | Full runs | Baseline |
| Opus 5.5 at `low` | Full runs when cost matters | Fewer thinking tokens; check flagged commands per README and feature accuracy |
| Sonnet 5.5 | Full runs on paid plans; incremental calls | Half the price. Check invented commands (flag rate) and description accuracy |
| Haiku 5.5 | Incremental descriptions of a few new functions | About 40× cheaper than Opus. Check that descriptions say what the code does, not what the name suggests |

## How to bring cost down

| Lever | Saving | Trade-off |
|---|---|---|
| Drift checks and incremental updates instead of full runs on push | ~78% for the Opus developer in the example ($16.40 → $3.53) | More code: fact diffs, a second small prompt to evaluate |
| Sonnet 5.5 for full runs | ~50% of those calls | Check the eval set |
| Effort `low` | Fewer thinking tokens | Check feature accuracy |
| Lower `DOCS_MAX_SYMBOLS` | Output scales with descriptions | Fewer AI descriptions; "No description yet." in the API pages |
| Lower `DOCS_MAX_CONTEXT_CHARS` | Input scales with the context | More files as outline only; check README quality on large repositories |
| Cache from the first regenerate on (in the MVP) | ~37% of a regenerate within 5 minutes | +10% on the regenerate that writes the cache |
| Skip unchanged repositories (same commit SHA and options) | 100% of repeated runs | None |
| Message Batches API for scheduled refreshes | 50% | Results within 24 hours: fine for a nightly refresh PR, not for the review screen |
| Plan limits on full runs | Caps cost per user | Must be generous enough to be useful |

## Measure it

- The MVP shows tokens and the estimated cost of every project, summed over all its runs, from the `usage` the API returns. Cost is priced by the model that actually answered, which matters when a server-side fallback handled a request.
- Regenerate a sample, and as soon as it is ready regenerate it again; `cache_read_input_tokens` in `GET /api/projects/<id>` should now be greater than 0. The first regenerate writes the cache; the first run doesn't.
- In production, log input, output and cache tokens per call with the call kind (`full`, `regenerate`, `incremental`), the time since the previous request on the same project, and the number of items described. The time since the previous request tells you whether caching first runs, or the 1-hour cache, would pay.
- Track **LLM cost per active developer per month** against the plan price. That number, not cost per run, tells you whether a plan is profitable.
