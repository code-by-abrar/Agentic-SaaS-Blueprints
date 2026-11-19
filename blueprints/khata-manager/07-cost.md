# 7. Cost

> These are **estimates** with stated assumptions, using list prices from November 2026. Prices and exchange rates change; check the current pricing pages and measure your own traffic before you set prices. See the [Disclaimer](../../DISCLAIMER.md).

This is the blueprint where cost decides the product. A support agent for an online store can spend 10 cents a conversation. A kiryana store might pay **Rs 300–1,000 a month in total**. Start from that number and work backwards.

## LLM cost per message

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Model calls per shopkeeper message | 3 | `find_customer`, then `record_entry`, then the reply (as in the MVP) |
| Average input per call | 4,000 tokens | System prompt + 7 tools (~2,200), recent history (~1,500), small tool results |
| Share of input read from cache | 75% | Prompt and tools never change; history repeats call to call |
| Average output per call (incl. thinking) | 250 tokens | Short Roman Urdu replies at `medium` effort |

Per message that is **12,000 input tokens** (9,000 cached, 3,000 not cached) and **750 output tokens**.

### Prices used (per million tokens)

| Model | Input | Cache read | Output |
|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4.00 | $0.20 | $20.00 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2.00 | $0.10 | $10.00 |
| Claude Haiku 5.5 (`claude-haiku-5-5`, prompts up to 100K tokens) | $0.10 | not used below | $0.50 |

### Result per message

| Model | Uncached input | Cached input | Output | **Per message** |
|---|---|---|---|---|
| Opus 5.5 | 3,000 × $4 = $0.0120 | 9,000 × $0.20 = $0.0018 | 750 × $20 = $0.0150 | **≈ $0.029** |
| Sonnet 5.5 | 3,000 × $2 = $0.0060 | 9,000 × $0.10 = $0.0009 | 750 × $10 = $0.0075 | **≈ $0.014** |
| Haiku 5.5 (no cache discount assumed) | 12,000 × $0.10 = $0.0012 | — | 750 × $0.50 = $0.0004 | **≈ $0.0016** |

(Token counts × price per million tokens.)

## Cost per shop per month

Assume **Rs 280 = $1** (check today's rate). A quiet shop sends 15 messages a day, a busy one 40 (30 days).

| Model | Quiet shop (450 messages) | Busy shop (1,200 messages) |
|---|---|---|
| Opus 5.5 | ≈ $13 ≈ **Rs 3,600** | ≈ $35 ≈ **Rs 9,700** |
| Sonnet 5.5 | ≈ $6.5 ≈ **Rs 1,800** | ≈ $17 ≈ **Rs 4,800** |
| Haiku 5.5 | ≈ $0.70 ≈ **Rs 200** | ≈ $1.90 ≈ **Rs 530** |

**What this means:** the MVP's default is right for building and for measuring quality, but a product priced at a few hundred rupees can't run every message through the top model with three calls each. The design has to change, not just the model name.

## How to get to a viable cost

Apply these in order, and **re-run the eval set after each one** ([09-risks-evals.md](09-risks-evals.md)):

| Lever | Effect | Effort |
|---|---|---|
| **Prompt caching** (already on; keep the prompt and tool list byte-for-byte stable) | Cached input is 20× cheaper on Opus 5.5 | Low |
| **Fewer calls per message**: let `record_entry` take a customer name and resolve it in code when there's exactly one match | 3 calls → 2 for most messages, about −33% | Low |
| **Short history**: start a new conversation every day (or after N messages), seeded with nothing | Input per call stays flat instead of growing all day | Low |
| **Lower effort** where evals hold | Fewer thinking tokens | Low |
| **Code fast path** for the most common shape, `<name> ko <number>` / `<name> ne <number> diye`, with a unique customer match: parse with rules, skip the model, reply from a template | Often a large share of messages need no LLM call at all; measure it on real data | Medium |
| **Cheaper model** after evals show equal accuracy on amounts, direction and customer | Up to ~18× cheaper per message (Haiku 5.5 vs Opus 5.5 above) | Medium |
| Send hard cases (voice transcripts with several entries, corrections) to a stronger model | Pay more only where it's needed | Medium |

A worked example: Haiku 5.5, 2 calls per message, and half the messages handled by the fast path. A quiet shop then costs about 450 × 0.5 × (2/3) × $0.0016 ≈ **$0.24 ≈ Rs 70 a month** in LLM cost. Still measure; your real numbers will differ.

Judge by **cost per correctly recorded entry**, not cost per call. A cheaper setup that writes one wrong amount a week will cost you the customer.

## Other running costs

| Item | How it's charged | Note |
|---|---|---|
| Speech-to-text | Per minute of audio (hosted) or GPU/CPU time (self-hosted) | 10 voice notes a day of ~10 seconds is about 50 minutes a month per shop. Check your provider's per-minute price |
| WhatsApp Business API | Provider fee + per-message charges that depend on country and message category | Replies inside the 24-hour window are cheaper than business-initiated templates (reminders). Check current rates for Pakistan |
| Hosting | VPS or cloud | See below |
| Backups | Object storage | Small |

## Infrastructure per month

Rough on-demand prices; use your provider's calculator for real numbers.

| Setup | Monthly | Good for |
|---|---|---|
| MVP on your laptop | $0 | Learning, demos |
| Option A: one VPS (2 vCPU / 4 GB) + off-site backups | ~$15–40 | Pilot, up to a few hundred shops |
| Option B: small cloud setup (containers, managed Postgres Multi-AZ, queue, load balancer) | ~$150–300 | Paying shops at scale, higher availability |

At 500 shops on one VPS, hosting is under 10 cents per shop per month. Model and messaging costs dominate.

## Measure it

- Store `input_tokens`, `output_tokens` and `cache_read_input_tokens` for every call, with `shop_id`.
- Track **LLM cost per shop per month** and **share of messages handled by the fast path**.
- Alert when a shop's daily cost jumps (a loop, a broken cache, or abuse) and cap messages per shop per day.
- Check caching works: `cache_read_input_tokens` should be well above zero from the second call of a conversation. The MVP shows token usage under each reply.
