# 7. Cost

> These are **estimates** with stated assumptions, using Claude list prices from November 2026 ([Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Prices change, and calls vary a lot in length and language. Measure your own: the MVP shows the estimated cost of every turn and every call. See the [Disclaimer](../../DISCLAIMER.md).

## The short version

- A **five-turn booking call costs about $0.054 on Claude Opus 5.5, $0.027 on Sonnet 5.5 and $0.0015 on Haiku 5.5**, with prompt caching. Without caching, the same call costs $0.16 on Opus 5.5.
- **Caching pays here**, unlike in blueprints whose requests come minutes apart. Every turn re-sends the whole call, the requests come seconds apart, and the history is only appended to, so almost every input token after the first request is a cache read.
- **The model choice decides whether the product makes money.** A busy workshop with 1,000 calls a month costs about $38 a month in tokens on Opus 5.5, $19 on Sonnet 5.5 and $1 on Haiku 5.5. On a phone line, per-minute charges for the line and the speech services come on top, and Opus 5.5 costs more than a small-business plan brings in.
- Because code enforces availability, read-back and prices, a cheaper model's mistakes become refused tool calls and rejected replies, not wrong bookings. That makes Sonnet 5.5 or Haiku 5.5 more realistic here than in most products. Choose with the eval set ([09-risks-evals.md](09-risks-evals.md)).

## LLM cost per call

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Shared prefix: tools, rules and business facts | 2,600 tokens | Measured from the MVP's code: the rules and facts are 3,355 characters (about 1,000 tokens), the seven tool definitions 4,244 characters of JSON (about 1,400 tokens), plus the instructions the API adds when tools are present. Check with the token counting endpoint |
| Per-call context (date, time, greeting) | 100 tokens | 386 characters |
| Caller words per turn | 20 tokens | One or two short spoken sentences |
| Tool results | 100 to 120 tokens | `find_slots` 292 characters, `hold_slot` 376, `confirm_booking` 354 |
| Output per request | 150 tokens | A short thinking block at `low` effort plus one to three sentences or one tool call. Thinking counts as output, and it comes back as input in later requests, because Opus 5.5 keeps earlier thinking blocks in the conversation |
| Requests per booking call | 9 | Five caller turns: four with one tool each (two requests) and one plain answer (one request) |

### Prices used

| Model | Input | Cache write (5 minutes) | Cache read | Output |
|---|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4 / million tokens | $5 | $0.20 | $20 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2 | $2.50 | $0.10 | $10 |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 (prompts up to 100K tokens) | $0.125 | $0.01 | $0.50 |

A cache write costs 1.25× the input price. A cache read costs 5% of it on Opus 5.5 and Sonnet 5.5, and 10% on Haiku 5.5.

### A booking call, request by request

The same call as in [03-agents.md](03-agents.md#example-a-booking-in-three-caller-turns), plus a question and a goodbye. Each request reads the previous request's prompt from cache and writes only what is new: the previous response and the new words or tool result.

| Request | What happens | Prompt tokens | Cache read | Cache write | Output |
|---|---|---|---|---|---|
| 1 | Turn 1, "oil change tomorrow morning" → `find_slots` | 2,720 | 0 | 2,720 | 150 |
| 2 | Slots → reply with three times | 2,970 | 2,720 | 250 | 150 |
| 3 | Turn 2, name, phone, car → `hold_slot` | 3,140 | 2,970 | 170 | 150 |
| 4 | Hold → read-back | 3,410 | 3,140 | 270 | 150 |
| 5 | Turn 3, "yes, please" → `confirm_booking` | 3,580 | 3,410 | 170 | 150 |
| 6 | Booking → code, one character at a time | 3,850 | 3,580 | 270 | 150 |
| 7 | Turn 4, "is there a waiting area?" → answer from the facts | 4,020 | 3,850 | 170 | 150 |
| 8 | Turn 5, "that's all, thanks" → `end_call` | 4,190 | 4,020 | 170 | 150 |
| 9 | Call ended → goodbye | 4,350 | 4,190 | 160 | 150 |
| **Total** | | **32,230** | **27,880** | **4,350** | **1,350** |

This table is a **cold** call: request 1 writes the shared prefix too. If another call of the same business started less than 5 minutes earlier, request 1 reads those 2,600 tokens instead (a **warm** call: 30,480 read, 1,750 written).

### Result

| Model | Cold call (cache read + write + output) | Warm call | No caching (input + output) |
|---|---|---|---|
| Opus 5.5 | $0.0056 + $0.0217 + $0.0270 → **$0.054** | **$0.042** | $0.1289 + $0.0270 → **$0.156** |
| Sonnet 5.5 | $0.0028 + $0.0109 + $0.0135 → **$0.027** | **$0.021** | $0.0645 + $0.0135 → **$0.078** |
| Haiku 5.5 | $0.0003 + $0.0005 + $0.0007 → **$0.0015** | **$0.0012** | $0.0032 + $0.0007 → **$0.0039** |

Caching cuts the cost by about 65% for a cold call and 73% for a warm one on Opus 5.5 and Sonnet 5.5. With caching, **output is half the Opus cost**: thinking tokens count, so effort matters.

Most small businesses get calls more than 5 minutes apart, so plan with the cold numbers, or use the 1-hour cache for the shared prefix ([below](#how-to-bring-cost-down)).

## Why caching pays here

A 5-minute cache write costs 1.25× the input price, and the entry lives 5 minutes from the **start** of the request that wrote or last read it. Caching only pays when the entry is read before it expires. In products where one request produces a draft that a person then reads for several minutes, caching that request mostly pays the write premium for nothing. Here the opposite is true:

| | A draft followed by human review | Voice Receptionist |
|---|---|---|
| Next request with the same prefix | Minutes later, after a person reads the draft | Within a second (tool round) or 5 to 30 seconds (the caller's next turn) |
| Share of input read from cache | Low | 87% of a cold call, 95% of a warm one |
| Verdict | Cache only from the first regenerate on | Cache everything, every request |

Three things keep it working, and each has a test in the MVP:

- **Nothing early in the prompt changes during a call.** The date, time and greeting are in `system[1]`, after the shared rules, and are fixed for the whole call. Notes from code go at the end, as `role: "system"` messages.
- **The history is only appended to.** Responses are stored as returned, thinking blocks included, and sent back unchanged.
- **The tool list and rules are byte-identical for every call of a business.** They are built only from the business file.

What breaks it: putting the current time in the system prompt, rewriting or trimming earlier messages, changing `effort` or the model in the middle of a call, or a business file that serializes differently each time. The symptom is `cache_read_input_tokens` staying near zero, which the MVP adds up per call.

## Cost per business per month

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Call mix | 40% bookings (9 requests), 35% single questions (3 requests), 15% look-ups and cancellations (7 requests), 10% callbacks (5 requests) | A guess for a car workshop; replace it with your call log |
| Average call | 70% of a booking call's cost | The mix averages 6.2 requests per call, 69% of 9 |
| Caching | Cold calls | Calls more than 5 minutes apart, as in most small businesses |
| Small business | 300 calls a month | About 12 a day, six days a week |
| Busy business | 1,000 calls a month | About 40 a day |

| Model | Average call | 300 calls a month | 1,000 calls a month |
|---|---|---|---|
| Opus 5.5 | $0.038 | **$11.41** | **$38.03** |
| Sonnet 5.5 | $0.019 | **$5.70** | **$19.01** |
| Haiku 5.5 | $0.0010 | **$0.31** | **$1.05** |

## The phone line

A browser widget has no per-minute cost: speech-to-text runs on your server and the browser speaks the reply. A phone line adds three per-minute charges:

| Item | Charged by | Notes |
|---|---|---|
| The phone line | Telephony provider or SIP trunk, per minute (incoming) plus a monthly fee per number | Local SIP trunks are often cheaper than international providers for local numbers |
| Streaming speech-to-text | Per audio minute (hosted), or a GPU you keep busy (self-hosted) | Self-hosting pays only with enough calls to keep the GPU busy |
| Text-to-speech | Per character or per minute of speech | Only the receptionist's words, roughly a third to a half of the call |

The example below **assumes $0.02 per minute for all three together** and calls of 2 minutes on average. That number is a placeholder: replace it with your providers' current prices before deciding anything.

## Example month

Two example plans for one business location. Prices are illustrative, chosen to show the method: compare the full cost per location with the plan price, not the cost per request.

| | Starter: $25 a month, 300 calls | Business: $75 a month, 1,000 calls |
|---|---|---|
| Phone line and speech services (2 minutes × $0.02 per call) | $12.00 | $40.00 |
| Servers, database, monitoring (share per location) | $3.00 | $5.00 |
| LLM, Opus 5.5 | $11.41 → total $26.41, **loss of $1.41** | $38.03 → total $83.03, **loss of $8.03** |
| LLM, Sonnet 5.5 | $5.70 → total $20.70, **margin $4.30 (17%)** | $19.01 → total $64.01, **margin $10.99 (15%)** |
| LLM, Haiku 5.5 | $0.31 → total $15.31, **margin $9.69 (39%)** | $1.05 → total $46.05, **margin $28.95 (39%)** |
| Browser widget only (no phone line), Sonnet 5.5 | Margin $16.30 (65%) | Margin $50.99 (68%) |

What this shows:

- On a phone line, **Opus 5.5 loses money on both plans**. It is the right default for building and for the eval baseline, not for a small-business price.
- With Sonnet 5.5, the phone line and speech services cost about twice as much as the LLM. After the model, the per-minute price is the biggest lever.
- Price the phone product per call or per minute above the quota, so a business with long calls doesn't eat the margin of the others.

## Which model?

Run the scripted call set ([09-risks-evals.md](09-risks-evals.md)) on each candidate before switching. What to watch for:

| Model | Watch for |
|---|---|
| Opus 5.5 at `low` (default) | Baseline for quality. Too expensive for most small-business plans on a phone line |
| Sonnet 5.5 at `low` | Half the price of Opus. Check that it resolves "the day after tomorrow", "next Friday" and loose service names ("car service") as well, and that its Urdu sounds natural |
| Haiku 5.5 at `low` | About 36× cheaper than Opus for a call, and faster. Check booking accuracy, refused tool calls per call (each is an extra round trip), Roman Urdu replies, and the price-check flag rate. Haiku 5.5 has no server-side fallback, so a declined request gets the fixed "can't help with that" line |

Choose one model per business (by plan, for example), not per turn: the prompt cache belongs to one model, and Opus 5.5's thinking blocks can't be read by a smaller model, so switching in the middle of a call costs a fresh cache write and loses earlier reasoning.

## How to bring cost down

| Lever | Saving | Trade-off |
|---|---|---|
| Sonnet 5.5 or Haiku 5.5 instead of Opus 5.5 | 50% to 97% of the LLM cost | Check quality on the eval set first, per language |
| 1-hour cache (`"ttl": "1h"`) on the shared-prefix breakpoint, when calls come 5 to 60 minutes apart | The 2,600-token prefix is read instead of written on most calls: $0.012 per call on Opus 5.5 (a cold call becomes a warm one) | The 1-hour write costs 2× the input price instead of 1.25×. A read refreshes the timer, so one call an hour keeps it alive. The 1-hour breakpoint must come before the 5-minute one, which it does here |
| Keep `effort` at `low` | Output is half of the cached cost; thinking is most of the output | Raise it only if evals show wrong services or dates |
| Short replies (the prompt asks for one to three sentences; longer replies are sent back) | Fewer output tokens, and shorter silences | None for a phone call |
| Facts in the prompt instead of a `get_prices` tool | One request instead of two for price and hours questions | The facts are part of the cached prefix, so they cost little |
| Fewer tool rounds: `find_slots` returns the next free day when a day is full | Saves a round trip on full or closed days | None |
| Cheaper phone and speech minutes (local SIP trunk, self-hosted speech-to-text on a shared GPU) | The biggest saving after the model | More to operate |
| Caps: 40 turns per call, 6 requests per turn, 30-second clips | Protects against loops and prank calls | A very long genuine call ends; offer a callback before the limit |

## Measure it

- The MVP shows the tokens and estimated cost of every turn and of the whole call, from the `usage` each response returns. Cost is priced by the model that actually answered, which matters when a server-side fallback handled a request.
- With a server-side fallback, `usage.iterations` lists every attempt. The MVP adds up the top-level `usage`, which covers the attempt that produced the reply, so a request that was declined part-way and retried on the fallback model may cost a little more than shown.
- Replace the 2,600-token assumption with a real count: send the MVP's tools and system prompt to the token counting endpoint.
- Check caching works: after the first request of a call, `cache_read_input_tokens` should cover almost the whole prompt and `input_tokens` should be near zero.
- In production, track **cost per call and per location per month** by model and language, next to the plan price. That number, not cost per request, tells you whether a plan is profitable.
