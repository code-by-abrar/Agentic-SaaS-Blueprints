# 7. Cost

> These are **estimates** with stated assumptions, using list prices from November 2026. Prices change; check the current pricing pages and measure your own traffic before you set prices. See the [Disclaimer](../../DISCLAIMER.md).

## LLM cost per conversation

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Customer messages per conversation | 3 | Typical short support chat |
| Model calls per customer message | 2 | One tool round (search or order lookup) + the final answer |
| Average input per call | 6,000 tokens | System prompt + tools (~1,500), history, 3 search results (~1,500) |
| Share of input read from cache | 60% | System prompt, tools and earlier turns repeat on every call |
| Average output per call (incl. thinking) | 400 tokens | Short replies at `medium` effort |

Per conversation that is **36,000 input tokens** (21,600 cached, 14,400 not cached) and **2,400 output tokens**.

### Prices used (per million tokens)

| Model | Input | Cache read | Output |
|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4.00 | $0.20 | $20.00 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2.00 | $0.10 | $10.00 |
| Claude Haiku 5.5 (`claude-haiku-5-5`, prompts up to 100K tokens) | $0.10 | not used below | $0.50 |

Writing a prefix to the cache the first time costs somewhat more than normal input; it is not shown separately here.

### Result

| Model | Uncached input | Cached input | Output | **Per conversation** | **Per 1,000 conversations** |
|---|---|---|---|---|---|
| Opus 5.5 | 14,400 × $4 = $0.058 | 21,600 × $0.20 = $0.004 | 2,400 × $20 = $0.048 | **≈ $0.11** | **≈ $110** |
| Sonnet 5.5 | 14,400 × $2 = $0.029 | 21,600 × $0.10 = $0.002 | 2,400 × $10 = $0.024 | **≈ $0.055** | **≈ $55** |
| Haiku 5.5 (no cache discount assumed) | 36,000 × $0.10 = $0.004 | — | 2,400 × $0.50 = $0.001 | **≈ $0.005** | **≈ $5** |

(Token counts × price per million tokens.)

Output tokens are about 45% of the Opus cost even though they are a small share of tokens, so **short replies and the right effort level matter**.

## Which model?

Start with `claude-opus-5-5` (the default) and build your eval set ([09-risks-evals.md](09-risks-evals.md)). Once you can measure quality, test cheaper options on the same eval set:

| Option | When it can make sense | Watch out for |
|---|---|---|
| Opus 5.5 at `low` effort | Simple FAQ-heavy traffic | Tool decisions on unusual cases |
| Sonnet 5.5 | High volume where evals show equal resolution and policy compliance | Re-tune prompts; check handoff behaviour |
| Haiku 5.5 for a first-pass router | Classifying the message (FAQ vs order vs complaint) before the main agent | No server-side refusal fallback on Haiku; extra moving part |

Judge by **cost per resolved conversation**, not cost per request: a cheaper model that resolves fewer conversations or hands off more can cost more overall, because human time is the most expensive part.

## Infrastructure cost per month

Rough on-demand prices; use your cloud provider's pricing calculator for real numbers.

| Setup | Monthly | Good for |
|---|---|---|
| MVP on your laptop | $0 | Learning, demos |
| Option A: one VPS (2 vCPU / 4 GB) + backups | ~$15–40 | Pilot, first few tenants |
| Option B: AWS small (2 Fargate tasks, RDS small instance, Redis, ALB, NAT, CloudFront, logs) | ~$150–300 | Paying customers, needs high availability |

A NAT gateway and the load balancer are a large share of a small AWS bill; they are fixed costs, so they matter less as traffic grows.

## Example month

A store with **5,000 conversations a month** on Opus 5.5, hosted on one VPS:

| Item | Cost |
|---|---|
| LLM: 5,000 × $0.11 | ≈ $550 |
| Embeddings (knowledge base re-sync + queries) | small (a few dollars at most) |
| VPS + backups | ≈ $30 |
| **Total** | **≈ $580 / month**, ≈ $0.12 per conversation |

If the agent resolves 70% of conversations without a human, that is 3,500 conversations a human didn't have to handle. Compare $580 with what those conversations would cost in support staff time for your business. That comparison is the core of your pricing.

## How to bring cost down

| Lever | Effect | Effort |
|---|---|---|
| **Prompt caching** (keep the system prompt and tools byte-for-byte stable; no timestamps in them) | Cached input is 20× cheaper than uncached on Opus 5.5 | Low |
| Return only the top 3–5 search results, and keep tool outputs short | Less input per call | Low |
| Ask for short replies in the prompt ("2 to 5 sentences") | Less output, the most expensive token type | Low |
| Lower **effort** on routes where evals show no quality loss | Fewer thinking tokens | Low |
| Start a new conversation (seeded with a summary) after long ones | Stops history from growing without bound | Medium |
| **Batch API** for offline jobs (nightly gap clustering, conversation summaries for analytics) | 50% cheaper than live requests | Medium |
| Cheaper model per route, **only after evals** | Large | Medium–high |

Check that caching works: `usage.cache_read_input_tokens` should be well above zero from the second call of a conversation onwards. If it stays at zero, something in the prompt prefix is changing on every request.

## Measure it

- Store `input_tokens`, `output_tokens` and `cache_read_input_tokens` for every model call (the `messages` table has columns for this).
- Show **cost per conversation** and **cost per resolved conversation** in the admin dashboard, per tenant.
- Alert when a tenant's daily cost jumps (abuse, a loop, or a prompt change that broke caching).
- The MVP already shows token usage under each reply in the demo page.
