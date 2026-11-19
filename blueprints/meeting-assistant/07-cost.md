# 7. Cost

> These are **estimates** with stated assumptions, using Claude list prices from November 2026 ([Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Prices change, and meetings vary a lot in length, language and how much is decided. Measure your own: the MVP shows the estimated cost of every meeting. See the [Disclaimer](../../DISCLAIMER.md).

## The short version

- Writing the notes for a **one-hour meeting costs about $0.15** on Claude Opus 5.5 in English, and about **$0.19** in Roman Urdu or Urdu, which use more tokens per word. A realistic range is **$0.10 to $0.25** per meeting hour.
- **Transcription on your own CPU costs about $0.01 to $0.02 per hour of audio** in server time when the server is busy. It is cheap, but slow: several minutes per meeting hour.
- Unlike most agent products, the **LLM is the biggest cost here**, not the infrastructure. The levers: the model, the effort level, batch processing, and skipping transcription when the meeting platform already gives you a transcript.

## LLM cost per meeting hour

### Assumptions

| Assumption | Value | Why |
|---|---|---|
| Words spoken per hour | 9,000 | About 150 words per minute with few pauses. Many meetings have less |
| Tokens per English word | 1.3 | Typical for English prose |
| Segment labels (`[S12 00:14:05] Sara: `) | ~2,500 tokens | About 250 segments per hour, ~10 tokens each |
| **Input tokens, English** | **15,000** | 11,700 transcript + 2,500 labels + ~1,000 system prompt and meeting details |
| **Input tokens, Roman Urdu or Urdu** | **25,000** | Assumes 1.5 to 2× as many tokens per word as English. The most uncertain number here: measure it with the token counting endpoint on your own transcripts |
| Output tokens (including thinking) | 4,500 | ~1,500 tokens of notes JSON (summary, ~8 topics, ~5 decisions, ~8 action items with quotes) + ~3,000 tokens of adaptive thinking at `medium` effort |

### Prices used

| Model | Input | Output |
|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`, default) | $4 / million tokens | $20 / million tokens |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2 | $10 |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 (prompts up to 100K tokens) | $0.50 |

The Message Batches API costs half of these prices, with results within 24 hours.

### Result

| Model | English (15,000 in / 4,500 out) | Roman Urdu or Urdu (25,000 in / 4,500 out) |
|---|---|---|
| Opus 5.5 | 15,000 × $4/M = $0.060 · 4,500 × $20/M = $0.090 → **$0.15** | $0.100 + $0.090 → **$0.19** |
| Sonnet 5.5 | $0.030 + $0.045 → **$0.075** | $0.050 + $0.045 → **$0.095** |
| Haiku 5.5 | $0.0015 + $0.00225 → **$0.004** | $0.0025 + $0.00225 → **$0.005** |
| Opus 5.5 via Batches | **$0.075** | **$0.095** |

Output is more than half of the Opus cost, even though it is far shorter than the input. Thinking tokens count as output, so the effort level matters.

### Which model?

Run your eval set ([09-risks-evals.md](09-risks-evals.md)) before switching. What to watch for:

| Model | Watch for |
|---|---|
| Opus 5.5 at `medium` (default) | Baseline |
| Opus 5.5 at `low` | Fewer tokens of thinking; check that it still separates real commitments from discussion |
| Sonnet 5.5 | Half the price. Check action item recall on long and mixed-language meetings |
| Haiku 5.5 | About 40× cheaper than Opus. Good for short, clear meetings (a 10-minute stand-up); check owners and dates carefully |

A sensible setup: Sonnet 5.5 or Haiku 5.5 for short meetings, Opus 5.5 for long or important ones, chosen by length or by a workspace setting.

## Transcription cost

| Option | Cost per hour of audio | Speed | Notes |
|---|---|---|---|
| faster-whisper `small` on your CPU (MVP) | ~$0.01–0.02 of server time, if the server is busy | 8 to 15 minutes per hour of audio on 8 threads | An 8-vCPU server at about $60/month (~$0.08/hour) transcribes about 5 audio hours per hour |
| faster-whisper `large-v3` on a cloud GPU | ~$0.02–0.10 | 1 to 5 minutes per hour of audio | Depends on the GPU price ($0.50–1.50/hour on demand) and on batching. More accurate, especially for Urdu |
| Hosted speech-to-text API | Priced per audio minute by the vendor | Fast, some real-time | Compare current list prices with the numbers above. Speaker labels are often included |
| Transcript from the meeting platform | $0 | Instant | Includes speaker names. Use it whenever you can |

Idle servers still cost money. At low volume, a CPU server that is also running the API is the cheapest choice. GPUs only pay off when they are kept busy or scale to zero.

## Infrastructure cost per month

| Scale | Meeting hours per month | API, database, storage | Transcription | LLM (Opus 5.5) | Total |
|---|---|---|---|---|---|
| Pilot (one team) | 50 | $0 on a laptop, or one $40 server | Same server | ~$8 | **~$10–50** |
| 1,000 users | 10,000 | ~$150 | 4 to 6 CPU workers, ~$250–400 (meetings come in peaks, so allow headroom) | ~$1,500 | **~$1,900–2,050** |
| 10,000 users | 100,000 | ~$600 | GPU workers scaling on the queue, ~$1,500–3,000 | ~$15,000 | **~$17,000–18,600** |

Storage stays small because audio is deleted after transcription: a one-hour transcript is about 50 KB.

## Example month

1,000 users on the Pro plan at $8 per user per month, using 10 meeting hours each on average:

| Item | Cost |
|---|---|
| Revenue | $8,000 |
| LLM, Opus 5.5 for every meeting | −$1,500 |
| Transcription (CPU workers) | −$300 |
| API, database, storage, monitoring | −$200 |
| **Gross margin** | **$6,000 (75%)** |
| Same, with Sonnet 5.5 for half of all meeting hours (LLM $1,125 instead of $1,500) | margin rises to ~$6,400 (80%) |

## How to bring cost down

| Lever | Saving | Trade-off |
|---|---|---|
| Use platform transcripts instead of transcribing | All transcription cost and time | Only for online meetings with an integration |
| Sonnet 5.5 or Haiku 5.5 for short or routine meetings | 50% to 97% of the LLM cost for those meetings | Check quality on your eval set first |
| Effort `low` for short meetings | Fewer thinking tokens (output is over half the cost) | May miss subtle commitments |
| Message Batches API when notes can wait (overnight processing) | 50% | Results within 24 hours, not minutes |
| A smaller Whisper model for clean audio | Faster, cheaper transcription | More errors in names and Urdu |
| Shorter segment labels (drop times, keep IDs) | ~10% of input tokens | Reviewers lose times in the notes view (keep them in the database) |
| Prompt caching for follow-up features (questions about one meeting) | Cache reads cost 5% of the input price | Only helps when the same transcript is sent more than once |
| Cap transcript length and audio minutes per plan | Protects against unusually long inputs | Very long meetings need splitting or a higher plan |

## Measure it

- The MVP shows tokens and the estimated cost of every meeting, from the `usage` the API returns. Cost is priced by the model that actually answered, which matters when a fallback model handled a request.
- Before trusting the Roman Urdu assumption, count tokens on a few of your real transcripts with the token counting endpoint.
- In production, log input tokens, output tokens, meeting length and language for every meeting, and track **cost per meeting hour** by language and model. That number, not cost per request, tells you whether a plan is profitable.
