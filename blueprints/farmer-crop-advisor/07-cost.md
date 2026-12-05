# 7. Cost

> These are **estimates** with stated assumptions, using list prices from November 2026. Prices, image token rules and exchange rates change; check the current pricing and vision pages, measure your own traffic with `count_tokens` and real usage logs, and see the [Disclaimer](../../DISCLAIMER.md).

Two things make this blueprint's cost different from a text agent: **photos are big inputs**, and **human experts are part of the service**. The second usually costs more than the first.

## How many tokens is a photo?

Image input is billed as tokens, and the count grows with **pixel area**. A useful rule of thumb is about one token per 28 × 28 pixel patch (check the current vision docs; the formula has changed between model generations):

| Long edge after resizing (4:3 photo) | Pixels | ≈ Tokens per photo |
|---|---|---|
| 2,576 px (the maximum current models read) | 2576 × 1932 | ~4,800 (capped) |
| **1,568 px (MVP default)** | 1568 × 1176 | **~2,400** |
| 1,024 px | 1024 × 768 | ~1,000 |
| 768 px | 768 × 576 | ~560 |

A phone photo straight from the camera (4000 × 3000) would be shrunk by the API anyway, but you'd still upload megabytes over a rural connection. Resize in the client and on the server.

Whether 1,024 px is enough to tell rust pustules from leaf spots is a question for **your eval set**, not for this table. Measure accuracy at two or three sizes before choosing.

## LLM cost per diagnosis

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Photos per diagnosis | 1 | Often 2–3 in practice; scale the photo share accordingly |
| Model calls per diagnosis message | 3 | `get_crop_guide`, `record_diagnosis`, then the reply (as in the MVP) |
| Input across the 3 calls | ~17,000 tokens | System prompt + 3 tools (~2,000 per call), the photo (~2,400 per call), guide entries (~900), tool results and earlier calls |
| Share of input read from cache | ~70% (12,200 cached, 4,800 not) | Calls 2 and 3 re-read call 1's prefix, photo included; prompt and tools are shared across farmers while traffic is steady |
| Output across the 3 calls (incl. thinking) | ~2,000 tokens | `high` effort: comparing signs and look-alikes takes some thinking; replies are short |
| Cache-write premium | Ignored | Small at this scale; include it in a real model of your traffic |

### Prices used (per million tokens)

| Model | Input | Cache read | Output |
|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4.00 | $0.20 | $20.00 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2.00 | $0.10 | $10.00 |
| Claude Haiku 5.5 (`claude-haiku-5-5`, prompts up to 100K tokens) | $0.10 | not used below | $0.50 |

### Result per diagnosis message

| Model | Uncached input | Cached input | Output | **Per diagnosis** |
|---|---|---|---|---|
| Opus 5.5 | 4,800 × $4 = $0.0192 | 12,200 × $0.20 = $0.0024 | 2,000 × $20 = $0.0400 | **≈ $0.062** |
| Sonnet 5.5 | 4,800 × $2 = $0.0096 | 12,200 × $0.10 = $0.0012 | 2,000 × $10 = $0.0200 | **≈ $0.031** |
| Haiku 5.5 (no cache discount assumed) | 17,000 × $0.10 = $0.0017 | — | 2,000 × $0.50 = $0.0010 | **≈ $0.0027** |

(Token counts × price per million tokens.)

A **follow-up message** without a new photo ("kitne din baad?") is about one or two calls with ~9,000 input tokens, mostly cached, and ~400 output tokens: roughly **$0.014** on Opus 5.5, **$0.007** on Sonnet 5.5, **$0.001** on Haiku 5.5.

### Per case

A typical case = 1 diagnosis + 2 follow-ups. Assume **Rs 280 = $1** (check today's rate).

| Model | Per case | In rupees |
|---|---|---|
| Opus 5.5 | ≈ $0.09 | ≈ **Rs 25** |
| Sonnet 5.5 | ≈ $0.045 | ≈ **Rs 13** |
| Haiku 5.5 | ≈ $0.005 | ≈ **Rs 1.4** |

## The bigger cost: expert time

Every case that goes to an expert costs expert minutes. A simple model:

```
expert cost per case (average) = escalation rate × (expert cost per hour ÷ cases reviewed per hour)
```

Worked example with **assumed** numbers (use your own): an expert costs the organisation Rs 1,000 an hour all-in and reviews 20 cases an hour → Rs 50 per reviewed case. If 40% of cases go to experts, that's **Rs 20 per case on average**, about the same as the whole Opus 5.5 model cost, and far more than Haiku's.

What this means:

- **The escalation rate is the main cost lever.** It comes down by improving the guide (fewer "unknown"), asking for better photos earlier, and showing safe first steps so fewer farmers ask for a person.
- **Never lower it by trusting the model more than evals justify.** A cheaper case that gives wrong spray advice is the most expensive outcome there is.
- **Make experts fast:** good photos, the model's observed signs, one-click answer templates for common confirmations, batch answers during an outbreak.

## How to reduce the model cost

Apply in order, and **re-run the photo eval set after each step** ([09-risks-evals.md](09-risks-evals.md)):

| Lever | Effect | Effort |
|---|---|---|
| **Prompt caching** (on; keep prompt, tools and photo bytes identical across calls) | Cached input is 20× cheaper on Opus 5.5 | Low |
| **Resize photos** to the smallest size that keeps accuracy | Fewer image tokens on every call that includes the photo | Low |
| **Cap photos per conversation** (MVP: 6) and start a new conversation for a new problem | History doesn't grow without limit | Low |
| **Fewer calls**: include the crop's guide entries in the first call when the farmer names the crop | 3 calls → 2 | Low |
| **Code check for bad photos** (blur, darkness) before calling the model | Saves a full call on unusable photos | Medium |
| **Lower effort** where evals hold | Fewer thinking tokens | Low |
| **Cheaper model** once evals show equal accuracy and calibration | Sonnet 5.5 ≈ half; Haiku 5.5 ≈ 18× less per case in this estimate | Medium |
| **Batch API** for non-urgent work (e.g. re-scoring old cases after a guide update) | Batch requests are discounted | Low |

Judge by **cost per correctly resolved case**, including expert time, not by cost per API call.

## Other running costs

| Item | How it's charged | Note |
|---|---|---|
| WhatsApp Business API | Provider fee + per-message charges that depend on country and message category | Expert answers sent later may need paid templates. Check current rates for Pakistan |
| Speech-to-text | Per minute (hosted) or compute (self-hosted) | Voice notes are short; measure real usage |
| Object storage | Per GB-month + requests | ~300 KB per cleaned photo; 100,000 photos ≈ 30 GB. Retention rules keep it small |
| Hosting | VPS or cloud | Below |
| Guide writing and review | Expert time | A real, recurring cost: guides need updating every season |

## Infrastructure per month

Rough on-demand prices; use your provider's calculator.

| Setup | Monthly | Good for |
|---|---|---|
| MVP on your laptop | $0 | Learning, demos |
| Option A: one VPS + object storage + off-site backups | ~$20–50 | A pilot with one partner |
| Option B: cloud (containers, managed Postgres Multi-AZ, queue, S3) | ~$200–400 | Several partners, seasonal peaks |

## Measure it

- Store `input_tokens`, `output_tokens` and `cache_read_input_tokens` per call, and the number and size of photos per case.
- Track **model cost per case**, **escalation rate**, **expert minutes per case** and **cost per resolved case**.
- Check caching: `cache_read_input_tokens` should be well above zero from the second call of every diagnosis. If not, something changes the photo bytes or the prompt between calls.
- Alert on sudden jumps (a loop, a broken cache, someone sending hundreds of photos) and cap messages per phone number per day.
