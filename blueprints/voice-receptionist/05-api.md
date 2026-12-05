# 5. API

The full product has three groups of endpoints: **calls** (the browser widget and the phone bridge use them), **phone webhooks** (the telephony provider calls them), and the **front desk** (staff use them, with a login). All responses are JSON. Times are local to the business unless the field ends in `_at` (UTC, ISO 8601).

## Calls

### Start a call

```http
POST /v1/calls
Content-Type: application/json

{"language": "ur", "channel": "web"}
```

`language` is `en`, `ur` or `auto`. It is a hint for speech-to-text; the receptionist replies in whatever language the caller actually uses.

```json
{
  "id": "c_8f2a91d04b3e",
  "status": "active",
  "turns": [
    {"turn_no": 0, "source": "greeting", "reply_lang": "en",
     "reply_text": "Hello, Raftaar Auto Care. I'm the workshop's AI assistant. ..."}
  ],
  "hold": null, "bookings": [], "callbacks": []
}
```

The greeting is fixed text: no model call.

### Take a turn

Send **either** a voice clip **or** text, as `multipart/form-data`:

```http
POST /v1/calls/c_8f2a91d04b3e/turns
Content-Type: multipart/form-data; boundary=...

audio=<clip.webm>
```

```http
POST /v1/calls/c_8f2a91d04b3e/turns
Content-Type: multipart/form-data; boundary=...

text=I need an oil change tomorrow morning
```

Response: the call, with the new turn as `last_turn`.

```json
{
  "id": "c_8f2a91d04b3e",
  "status": "active",
  "last_turn": {
    "turn_no": 1,
    "source": "voice",
    "caller_text": "I need an oil change tomorrow morning",
    "reply_text": "Tomorrow, Tuesday, I have 9, 9:30 or 10 in the morning. Which time suits you?",
    "reply_lang": "en",
    "stt_ms": 1240,
    "llm_ms": 2310,
    "tools": [{"name": "find_slots", "ok": true, "code": "ok", "changed": []}],
    "flags": [],
    "usage": {"model_calls": 2, "input_tokens": 0, "cache_read_input_tokens": 2720,
              "cache_creation_input_tokens": 2970, "output_tokens": 300, "cost_usd": 0.0214}
  },
  "hold": null,
  "bookings": [],
  "callbacks": [],
  "usage": {"model_calls": 2, "cost_usd": 0.0214},
  "warning": ""
}
```

(Values are illustrative.) `reply_lang` tells the client which voice to use: `ur` for Urdu script, `en` for English and Roman Urdu. `hold`, `bookings` and `callbacks` are the call's current state from the database, so the screen always shows what is real, whatever the receptionist said. The Messages API history (with thinking blocks) never leaves the server.

`warning` is set when the Claude API failed during the turn. The caller still gets a spoken apology (`reply_text`), and the turn is recorded with `flags: ["api_error"]`.

### Other call endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/calls/{id}` | The call with all turns and its current state |
| `POST` | `/v1/calls/{id}/end` | The caller hung up; releases any held slot |
| `GET` | `/v1/calls?from=&to=` | Call log (front desk) |

## Phone webhooks (full product)

Telephony providers differ in their exact formats, but the shape is the same:

| Method | Path | Called when | Returns |
|---|---|---|---|
| `POST` | `/v1/phone/incoming` | A call arrives at the business's number | Instructions to answer and stream audio to `wss://…/v1/phone/stream/{call_id}` |
| `WS` | `/v1/phone/stream/{call_id}` | During the call | Receives caller audio frames; sends reply audio frames and "stop playback" when the caller interrupts |
| `POST` | `/v1/phone/status` | The call ends, fails or is transferred | `204` |

Verify the provider's signature on every webhook request, and reject requests without it. A phone call creates a normal call record with `channel: "phone"` and `caller_number`, and each detected end of speech becomes one turn, through the same code as the browser.

## Front desk

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/bookings?day=2026-11-24` | Day sheet: opening hours, bays, bookings |
| `POST` | `/v1/bookings` | Staff books by hand (same capacity check, `source: "staff"`) |
| `POST` | `/v1/bookings/{code}/cancel` | Staff cancels |
| `GET` | `/v1/callbacks?status=open` | Callbacks to make |
| `POST` | `/v1/callbacks/{id}/done` | Mark a callback done |
| `GET/PUT` | `/v1/business` | Services, hours, closed dates, policies (admin only; each change makes a new version) |

Example day sheet:

```json
{
  "date": "2026-11-24",
  "day": "Tuesday 24 November",
  "bays": 3,
  "open": ["09:00-19:00"],
  "bookings": [
    {"code": "K7MP", "start": "10:00", "end": "10:30", "service": "Engine oil change",
     "customer_name": "Ali Raza", "car": "Honda City 2019", "phone": "0300-1234567", "status": "booked"}
  ]
}
```

## Errors

| Status | When | Example `detail` |
|---|---|---|
| `404` | Unknown call or callback | `Unknown call` |
| `409` | The call has ended, the turn limit was reached, or a turn is already running | `The previous turn is still being answered.` |
| `413` | Voice clip over the size limit | `That recording is too large.` |
| `415` | Unsupported audio type | `Unsupported audio type .exe.` |
| `422` | Empty turn, both audio and text, text too long, speech-to-text found nothing | `I couldn't hear any speech. Hold the button while you talk.` |

Errors in speech-to-text don't use up a turn: nothing was said to the receptionist. A failure of the Claude API is **not** an HTTP error: the caller hears an apology and can repeat themselves, and `warning` explains it on screen.

## MVP endpoints

The MVP serves the same shapes without the `/v1` prefix and without login:

| Method | Path |
|---|---|
| `GET` | `/` (the page), `/health`, `/api/business` |
| `POST` | `/api/calls`, `/api/calls/{id}/turns`, `/api/calls/{id}/end` |
| `GET` | `/api/calls`, `/api/calls/{id}` |
| `GET` | `/api/bookings?day=YYYY-MM-DD` (default today) |
| `GET` | `/api/callbacks?status=open\|done\|all` |
| `POST` | `/api/callbacks/{id}/done` |

FastAPI also serves interactive docs at <http://localhost:8000/docs>.
