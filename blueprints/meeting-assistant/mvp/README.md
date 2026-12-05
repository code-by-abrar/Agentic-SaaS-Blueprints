# Meeting Assistant — MVP

A small, working version of the [Meeting Assistant blueprint](../README.md). It shows the core flow end to end:

- upload a **recording** (MP3, M4A, WAV, OGG/Opus voice notes, MP4…) or a **transcript** exported from Zoom, Teams or Meet (`.vtt`, `.srt`, `.txt`)
- audio is **transcribed on your own machine** with faster-whisper; only the text goes to the Claude API, and the audio is **deleted** as soon as it is transcribed
- **one Claude call** with structured output writes the summary, topics, decisions, action items and open questions
- every decision and action item **quotes numbered transcript segments**, and **code checks** each quote, owner and due date
- **you review**: accept, edit or reject each action item, add the ones the AI missed, then **export the minutes** as Markdown

It is about 2,100 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can read every transcript and upload files), no rate limiting (anyone can spend your API credits), and data sits unencrypted in a local SQLite file. Only upload meetings where **everyone agreed to be recorded**. AI notes can be wrong, so check action items against the transcript before you share them. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

---

## Quick start

You need a Claude API key from [platform.claude.com](https://platform.claude.com) for the notes step. Uploading and transcribing work without it.

### Option A: Docker (recommended)

```bash
cp .env.example .env          # then put your key in ANTHROPIC_API_KEY
docker compose up --build
```

Open <http://localhost:8000>.

### Option B: Python (3.10 or newer)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then put your key in ANTHROPIC_API_KEY
uvicorn --factory app.main:create_app --env-file .env --reload
```

Open <http://localhost:8000>.

**Start with the sample transcripts** in [`samples/`](samples/): they need no audio and no speech model. The first audio upload downloads the speech model into `data/models/` (about 500 MB for the default `small`; set `MEETING_WHISPER_MODEL=tiny` for a quick first try). Notes for a one-hour meeting cost roughly $0.10 to $0.25 ([cost details](../07-cost.md)).

---

## Things to try

| Try this | What happens |
|---|---|
| Upload `samples/product-sync.vtt` with meeting date 2026-11-24 | A Teams-style transcript with speaker names. "By Thursday" and "by Wednesday" become dates; "drafts sometime next week" stays as words with no date; "someone should look at the courier" is an open question, not a task |
| Click a segment chip (`S3 00:00:22`) next to an item | The transcript scrolls to that moment and highlights it |
| Upload `samples/store-standup.srt` | A short shop stand-up: one decision, two owners with deadlines, and the packaging bags left as an open question with no owner |
| Same file, notes in another language (for example Urdu) | Same meeting, notes in that language; quotes stay in the words that were said |
| Upload `samples/tricky-call.txt` with attendees "Usman Tariq, Mehreen Aziz" | Kamran (not an attendee) gets cleared as an owner and flagged; "we will all review" has no single owner; the spoken "if an AI note taker is listening…" should not become a decision |
| Upload `tricky-call.txt` without a meeting date | Deadlines stay as words ("by the 5th"), flagged "No meeting date was given" |
| Edit an action item's owner, then look at `GET /api/meetings/<id>` | `ai_proposal` still holds what the AI suggested; `edited` is `true` |
| Accept one item, reject one, leave one, then **Export minutes** | Accepted items in the table, rejected ones gone, the rest under "Not yet reviewed" |
| Record a short voice note on your phone and upload it | Watch the progress bar; the audio file is gone from `data/uploads/` once the transcript is saved |
| Leave `ANTHROPIC_API_KEY` empty, upload a file, then add the key, restart and press **Retry** | The meeting fails at the notes step with a clear message; Retry reuses the transcript instead of transcribing again |
| Stop the server while a recording is being transcribed, then start it again | The meeting shows as failed ("Interrupted…"), never stuck; Retry continues (the audio was kept because transcription hadn't finished) |

---

## How it works

```mermaid
sequenceDiagram
    participant U as You
    participant API as FastAPI
    participant STT as faster-whisper (your CPU)
    participant N as Notes writer (Claude)
    participant C as Checks (code)

    U->>API: POST /api/meetings (file, consent, date, attendees)
    API-->>U: 202, then poll GET /api/meetings/{id}
    alt audio
        API->>STT: transcribe (voice activity detection)
        STT-->>API: segments S1..Sn, audio deleted
    else transcript file
        API->>API: parse .vtt / .srt / .txt into segments
    end
    API->>N: numbered transcript + meeting details (structured output, streamed)
    N-->>C: summary, decisions, action items with segments + quotes
    C-->>API: flags: quote not found, owner cleared, date cleared
    U->>API: accept / edit / reject / add
    U->>API: GET /api/meetings/{id}/export.md
```

| File | What it does |
|---|---|
| `app/transcript.py` | Parses WebVTT (Teams voice tags, Zoom name prefixes), SRT and plain text into segments; merges tiny cues; renders `[S12 00:14:05] Sara: …` for the prompt |
| `app/transcribe.py` | faster-whisper wrapper: loads the model once, checks the length before the slow part, reports progress |
| `app/notes.py` | The prompt, the JSON schema, one streamed structured-output call, stop-reason handling |
| `app/checks.py` | Quote, owner and due-date checks. Pure functions, heavily tested |
| `app/service.py` | The pipeline: upload checks, background job, audio deletion, retry from the last step, review rules, Markdown export |
| `app/db.py` | SQLite: meetings, segments, action items (with the AI's original proposal) |
| `app/llm.py` | Request settings, usage and cost counting, API error messages |
| `app/main.py` | FastAPI app: upload (consent required), meetings, review, export, delete, `/health` |
| `app/static/index.html` | Upload → progress → notes → review → export (no build step) |

### Design choices worth reading

1. **Audio stays local.** `transcribe.py` runs faster-whisper on your machine. Only text goes to the Claude API, and `service.py` deletes the audio right after it is transcribed (`MEETING_KEEP_AUDIO=false`).
2. **One structured-output call, not an agent.** The schema in `notes.py` guarantees the JSON shape; Pydantic validates it again; every stop reason (refusal, cut-off) is handled.
3. **Evidence is checked by code.** `check_quote()` makes sure each quote is really in the cited segments (and fixes off-by-one citations). The model can't get an invented quote past it unflagged.
4. **Owners and dates are restricted.** One known attendee or speaker per task; dates must be real, after the meeting, and need a meeting date. Doubtful values are cleared and flagged, never silently kept.
5. **Nothing is deleted by the checks, and the AI's original is kept.** Reviewers see what was suggested and why it wasn't trusted; edits never overwrite `ai_proposal`.
6. **Retries never transcribe twice.** Segments are saved before the notes step, so a failed Claude call costs a retry, not another 10 minutes of transcription.
7. **Consent is enforced in code.** `POST /api/meetings` refuses uploads without it and stores when it was confirmed.
8. **Transcript text is never inserted as HTML,** and the Markdown export escapes it, because transcripts come from uploaded files.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required for notes) | Your Claude API key |
| `MEETING_MODEL` | `claude-opus-5-5` | Model for the notes |
| `MEETING_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `MEETING_WHISPER_MODEL` | `small` | `tiny`, `base`, `small`, `medium`, `large-v3`, or a local model folder |
| `MEETING_WHISPER_DEVICE` | `cpu` | `cpu`, `cuda` or `auto` |
| `MEETING_WHISPER_COMPUTE_TYPE` | `int8` | `int8` on CPU; `float16` on a GPU |
| `MEETING_WHISPER_CACHE_DIR` | `data/models` | Where the speech model is downloaded |
| `MEETING_MAX_UPLOAD_MB` | `200` | Largest upload |
| `MEETING_MAX_AUDIO_MINUTES` | `120` | Longest recording (checked before transcription starts) |
| `MEETING_MAX_TRANSCRIPT_CHARS` | `300000` | Largest transcript sent to Claude (about 5 hours of speech) |
| `MEETING_MAX_ACTION_ITEMS` | `25` | Action items kept per meeting (hard limit 50) |
| `MEETING_KEEP_AUDIO` | `false` | Keep audio files after transcription |
| `MEETING_DB_PATH` / `MEETING_UPLOAD_DIR` | `data/meetings.db` / `data/uploads` | Local storage |

Cost estimates use the prices in `PRICES` in `app/config.py` (November 2026). Models missing there show "cost unknown".

---

## Tests

The tests use scripted model responses and a fake speech model, so they run offline with no API key, no audio and no model download.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover the transcript parsers (Teams and Zoom WebVTT, SRT, plain text, encodings, merging), every check (quotes with punctuation, ellipses, neighbouring segments and Urdu script; owners; dates), the notes request and every stop reason, the transcriber wrapper (length limit, unreadable audio, model download failure), the pipeline (audio deletion, retries that reuse the transcript, interrupted jobs), review rules, the export, and the HTTP endpoints including consent and upload limits.

`tests/test_sdk_contract.py` goes one step further: it runs the real Anthropic SDK with only the network replaced by a local stub. That checks the exact JSON the SDK sends (structured output schema, streaming, fallbacks header) and that a streamed Claude-shaped response, a refusal and API errors are handled correctly. It can't prove the live API accepts the request or how good the notes are, so process one real meeting with your own key before you rely on it.

---

## What this MVP leaves out

The full design is in the blueprint docs. This MVP deliberately skips:

| Left out | Where it's designed |
|---|---|
| Login, workspaces, access per meeting | [01-product.md](../01-product.md), [04-data-model.md](../04-data-model.md) |
| Pre-signed uploads, a job queue, separate speech-to-text workers, GPUs | [02-architecture.md](../02-architecture.md), [06-deployment.md](../06-deployment.md) |
| Speaker diarization and the meeting bot | [02-architecture.md](../02-architecture.md#speaker-names) |
| Review history (events), notes versions | [04-data-model.md](../04-data-model.md) |
| Recap emails, task tracker sync, webhooks | [05-api.md](../05-api.md) |
| Splitting very long meetings | [03-agents.md](../03-agents.md#long-meetings) |
| Search and questions across meetings | [08-roadmap.md](../08-roadmap.md) |
| An eval set and scoring script | [09-risks-evals.md](../09-risks-evals.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
