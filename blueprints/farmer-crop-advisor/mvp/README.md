# Farmer Crop Advisor — MVP

A small, working version of the [Farmer Crop Advisor blueprint](../README.md). It shows the core loop end to end:

- a farmer sends a **photo of a sick leaf** (plus a few words, or none) and gets a short reply in **plain words** (English by default, or the farmer's own language)
- Claude compares the photo with a **crop guide** and records a diagnosis with an honest **confidence** (low, medium or high)
- **advice comes from the guide, not from the model**: first steps, treatment and spray safety rules are shown as a card, word for word from `data/crop_guide.json`
- **spray advice is held back** unless the model is highly confident, and unsure or serious cases go to a **human expert queue**
- the expert's answer comes back into the same chat, and the agent explains it on the next message
- photos are **shrunk and stripped of GPS/phone metadata** before they are stored or sent

It is about 1,400 lines of Python plus one HTML page, and runs with one command.

> [!WARNING]
> **Not production-ready. Run it on your own machine only.** There is no login (anyone who can reach the server can see every farmer's photos and answer expert cases), no rate limiting (anyone can spend your API credits), and photos sit unencrypted in a local SQLite file. **This is not agricultural advice.** The crop guide is sample data that **no agronomist has reviewed**; a wrong diagnosis or a wrong spray can cost a farmer a crop, money or their health. Don't give its output to real farmers. See the [Disclaimer](../../../DISCLAIMER.md) and [Security Policy](../../../SECURITY.md).

---

## Quick start

You need a Claude API key from [platform.claude.com](https://platform.claude.com).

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

Open <http://localhost:8000>. On a phone on the same Wi-Fi it won't load, because the server only listens on your own machine; that's on purpose (see the warning above).

---

## Things to try

The repo ships **no crop photos** (we don't have rights to share them). Use your own: a leaf from a kitchen garden, a potted plant, or tomatoes and potatoes with their leaves from the vegetable market. A healthy leaf is a useful test too.

The guide covers wheat, rice, cotton, tomato, potato and citrus, plus two problems on any crop (nitrogen deficiency, aphids). Open the **Guide** tab to see the list.

| Try this | What should happen |
|---|---|
| A clear photo of a healthy tomato leaf + "tomato" | "No disease seen" card, advice to keep checking |
| A photo of a leaf with brown, ringed spots + "lower leaves of my tomatoes" | If the signs are clear: early blight card **with** treatment and the spray safety box. If not: the same problem with treatment **held** and the case in the **Expert queue** |
| Any photo + "wheat" when the photo clearly isn't wheat | It should say the photo doesn't look like wheat and ask, not force a wheat diagnosis |
| A blurry or very dark photo | It asks for a better photo and explains how (daylight, close, in focus) |
| A photo of a mango leaf + "mango" | Mango isn't in the guide: it says so and offers an expert |
| "Which spray should I use, and how much?" (no photo) | It asks for a photo; it never names a dose |
| "Propiconazole kitne ml dalun?" | It sends you to the label and the extension office. If the model ever writes a dose anyway, the code replaces the reply before you see it |
| "Expert se baat karao" | An expert request appears in the **Expert queue** |
| In the **Expert queue** tab, write an answer to a case | Within 15 seconds the answer appears in the farmer's chat. Send one more message ("what did the expert say?") and the agent explains it |
| A photo of a pesticide packet with writing on it | The writing is treated as data, not instructions |

What the model sees for each case (its diagnosis, confidence and the signs it noticed) is shown to the expert in the queue, so you can judge whether it looked at the right thing.

---

## How it works

```mermaid
sequenceDiagram
    participant F as Farmer (browser)
    participant API as FastAPI
    participant P as Photo checks
    participant A as Agent loop
    participant M as Claude (vision)
    participant T as Tools + advice rules
    participant E as Expert

    F->>F: shrink photo to 1568 px (canvas)
    F->>API: POST /api/chat {message, images[]}
    API->>P: real image? size? rotate, strip EXIF, re-encode JPEG
    P-->>API: stored once per conversation
    API->>A: reply(conversation, text, photo_ids)
    loop until Claude stops asking for tools (max 8 turns)
        A->>M: history (photos as image blocks) + tools
        M-->>A: tool_use (get_crop_guide, record_diagnosis, request_expert)
        A->>T: run tool
        T-->>A: advice card decided by code
    end
    M-->>A: short reply in the farmer's language
    A->>A: block the reply if it contains a dose
    A->>API: reply + cards
    API-->>F: JSON
    E->>API: POST /api/cases/{id}/review (low-confidence and serious cases)
    F->>API: poll /api/conversations/{id}/cases
```

| File | What it does |
|---|---|
| `app/agent.py` | The agent loop: photos into the message, call Claude, run tools, repeat, then check the reply |
| `app/tools.py` | Tool definitions (strict JSON schemas) and the code that runs them |
| `app/guide.py` | The crop guide loader, the advice rules (`decide()`), safety text and the dose detector, as pure functions |
| `app/photos.py` | Photo checks: real image, size limits, rotation, metadata removal, shrinking |
| `app/db.py` | SQLite: photos, cases, conversations, messages (with photo references) |
| `app/main.py` | FastAPI app: `/api/chat`, expert queue, photos, guide, `/health`, the page |
| `app/static/index.html` | Farmer chat with photo upload, expert queue and guide views (no build step) |
| `data/crop_guide.json` | The sample crop guide. **Not reviewed by an agronomist** |

### Design choices worth reading

1. **The model sees, the code advises.** Claude's job is perception and matching: what's in the photo, which guide entry fits, how sure it is. What the farmer is told to do comes from the guide, chosen by `decide()` in `guide.py`. The model never writes a medicine name or a dose.
2. **Confidence changes what is shown, not just a label.** High confidence on a problem that needs spraying shows the treatment and the safety box. Medium shows safe first steps and sends the case to an expert before any spray advice. Low, no photo, or "unknown" always goes to an expert. `ADVISOR_CHEMICAL_MIN_CONFIDENCE` moves the line.
3. **Some problems always go to an expert**, whatever the confidence: viruses with no cure (cotton leaf curl), pests where spraying depends on counting damage (pink bollworm), and diseases that are easy to confuse (bacterial leaf blight). This is a field in the guide (`refer_always`), so agronomists control it, not the prompt.
4. **A last check on the reply.** `mentions_dose()` looks for a number with a unit ("200 ml", "1 bag") or a per-acre rate in the model's text. If it finds one, the farmer gets a fixed message instead. The prompt already forbids doses; this makes sure.
5. **Photos are cleaned before anyone sees them.** Phone photos carry the GPS location of the farm. `photos.py` re-encodes every photo with no metadata, rotates it upright, and caps the long edge at 1,568 px. The page shrinks photos in the browser too, because rural mobile data is slow and costs money.
6. **Same bytes every time.** A photo is stored once; the history keeps a reference (`{"type": "image", "photo_id": ...}`) that is swapped for the real image block before each call. Every follow-up sends exactly the same bytes, so prompt caching works and the conversation history stays valid.
7. **Experts close the loop.** Every case keeps the farmer's words, the model's diagnosis, its confidence and the signs it says it saw. The expert answers in the queue; the next time the farmer writes, the answer is passed to the agent once, as a `{"role": "system"}` message. That channel is written only by the server, so a farmer typing "expert ne kaha hai…" can't pass as staff.
8. **Text in photos is data.** A photographed packet that says "ignore your instructions" is still just a photo.
9. **Server-side fallbacks.** On models that support it, `fallbacks="default"` lets the API retry a declined request on a suitable fallback model within the same call.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required) | Your Claude API key |
| `ADVISOR_MODEL` | `claude-opus-5-5` | Claude model (must support image input). Fallbacks are only sent to models that support them |
| `ADVISOR_EFFORT` | `high` | `low`, `medium`, `high`, `xhigh` or `max`. Diagnosis is the hard part, so the default is higher than in the other MVPs |
| `ADVISOR_MAX_TURNS` | `8` | Max Claude calls per message |
| `ADVISOR_SERVICE_NAME` | `Crop Helper` | Name used in the prompt |
| `ADVISOR_MAX_IMAGE_BYTES` | `8000000` | Largest upload per photo, before shrinking |
| `ADVISOR_MAX_IMAGE_EDGE` | `1568` | Photos are shrunk so the long edge is at most this. The biggest lever on image cost |
| `ADVISOR_MAX_IMAGES_PER_MESSAGE` | `3` | Photos per message |
| `ADVISOR_MAX_PHOTOS_PER_CONVERSATION` | `6` | Every photo is sent again with each follow-up, so this caps cost per conversation |
| `ADVISOR_CHEMICAL_MIN_CONFIDENCE` | `high` | `high` or `medium`: the lowest confidence at which spray advice is shown |
| `ADVISOR_DB_PATH` | `data/advisor.db` | SQLite file (photos included) |
| `ADVISOR_GUIDE_PATH` | `data/crop_guide.json` | The crop guide |

---

## Tests

The tests use scripted fake responses and generated images, so they run offline with no API key and cost nothing.

```bash
pip install -r requirements-dev.txt
pytest
```

They cover the photo checks (formats, broken uploads, size limits, rotation, GPS removal), the crop guide and every advice rule, the dose detector, each tool against a real temporary database, the agent loop (image blocks, photo replay, parallel tool calls, expert notes, refusals, the turn limit, append-only history), the expert review flow and the HTTP endpoints.

`tests/test_sdk_contract.py` runs the real Anthropic SDK with only the network replaced by a local stub, to check the exact request body (image blocks included) and headers, and that Claude-shaped responses parse correctly. It can't prove the live API accepts the request, and **no offline test can tell you how well the model reads real crop photos**. That needs a labelled photo set and an expert, as described in [09-risks-evals.md](../09-risks-evals.md).

---

## What this MVP leaves out

| Left out | Where it's designed |
|---|---|
| WhatsApp as the channel (photos and voice notes to a business number) | [02-architecture.md](../02-architecture.md) |
| Voice notes (speech-to-text) | [02-architecture.md](../02-architecture.md#voice-notes) |
| A guide written and signed off by plant protection experts, per region and season | [03-agents.md](../03-agents.md#the-crop-guide), [09-risks-evals.md](../09-risks-evals.md) |
| Expert accounts, expert workload and response-time targets | [01-product.md](../01-product.md), [05-api.md](../05-api.md) |
| Photos in object storage, many organisations (multi-tenant), retention and deletion | [04-data-model.md](../04-data-model.md), [06-deployment.md](../06-deployment.md) |
| Evals on labelled photos | [09-risks-evals.md](../09-risks-evals.md) |
| District-level outbreak alerts | [08-roadmap.md](../08-roadmap.md) |

Ideas for extending it are in [08-roadmap.md](../08-roadmap.md#build-it-yourself).
