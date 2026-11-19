# 5. API

## Endpoint groups and their auth

| Group | Who calls it | Auth (full product) |
|---|---|---|
| Farmer chat | Web page / app | Phone number verified by OTP, session token |
| WhatsApp webhook | WhatsApp provider | Signature check on every request |
| Expert API | Expert console | Staff login, role `expert`, tenant from the token |
| Guide API | Guide editor | Role `guide_editor`; publish needs a second reviewer |
| Partner API | Partner dashboards | API key per organisation, aggregates only |

## Farmer API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/chat` | Send photos and/or text, get the reply and advice cards |
| `GET` | `/api/conversations/{id}/cases` | Cards for this conversation, including expert answers (the page polls this) |
| `GET` | `/api/guide` | Which crops and problems are covered |

### `POST /api/chat`

Request (the MVP takes base64 photos in JSON; a production web client would upload to object storage first and send IDs):

```json
{
  "conversation_id": null,
  "message": "gandum ke patte peele ho rahe hain",
  "images": ["data:image/jpeg;base64,/9j/4AAQ..."]
}
```

Response:

```json
{
  "conversation_id": "conv_3f9a1c0e2b7d4a55",
  "reply": "Ye peeli kungi (zard zang) lagti hai, lekin photo se pakka nahi keh sakta. Neeche diye gaye qadam aaj hi karein; expert jald jawab dega.",
  "photo_ids": ["P-8C21AF"],
  "cards": [
    {
      "case_id": "K-1A2B3C",
      "status": "expert_review",
      "crop": "wheat",
      "problem_id": "wheat-yellow-rust",
      "title": "Peeli kungi (zard zang) (Yellow (stripe) rust)",
      "confidence": "medium",
      "urgent": true,
      "first_steps": ["Khet ka chakkar lagayen aur dekhein ke bimari kitne hisse mein hai.", "..."],
      "treatment": [],
      "safety": [],
      "note": "Spray ka mashwara expert ki tasdeeq ke baad milega. Tab tak neeche diye gaye qadam uthayen."
    }
  ],
  "usage": {"input_tokens": 14210, "output_tokens": 1630, "cache_read_input_tokens": 6100}
}
```

Rules checked before the model is called: at least a photo or some text; at most 3 photos per message and 6 per conversation; every photo must be a real JPEG/PNG/WebP under the size limit. Photos are cleaned and stored before the agent runs; the same photo sent again is reused, not stored twice.

## Expert API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/cases?status=expert_review` | The queue |
| `GET` | `/api/cases/{id}` | One case: photos, farmer text, model diagnosis, confidence, observed signs, card shown |
| `POST` | `/api/cases/{id}/review` | Answer the farmer. MVP body: `{"note": "..."}`. Full product adds `verdict` and `corrected_problem_id` |
| `GET` | `/api/photos/{id}` | A cleaned photo (MVP). Production returns a short-lived signed URL instead |

A review is final in the MVP (`409` if the case isn't waiting for an expert). In production, a senior expert can add a second review.

## Errors

| Status | When | Body `detail` (shown to the farmer where it makes sense) |
|---|---|---|
| `404` | Unknown conversation, case or photo | `Unknown conversation_id` |
| `409` | Reviewing a case that isn't waiting for an expert | `Case is advised, not waiting for an expert` |
| `422` | No photo and no text; too many photos; broken or unsupported photo; photo limit for the conversation | Roman Urdu, e.g. `Ye file photo nahi lagti. JPG, PNG ya WebP photo bhejein.` |
| `500` | API key missing or invalid | Setup message for the operator |
| `502` | Claude API error or unreachable | `Claude API error (529). Please try again.` |
| `503` | Rate limited | `Abhi rush hai. Thori der baad dobara koshish karein.` |

## WhatsApp webhook

```mermaid
sequenceDiagram
    participant WA as WhatsApp provider
    participant H as POST /webhooks/whatsapp
    participant Q as Queue
    participant W as Worker

    WA->>H: message (text / image media_id / audio media_id)
    H->>H: verify signature, dedupe by message id
    H->>Q: enqueue(farmer phone hash, message)
    H-->>WA: 200 within seconds
    Q->>W: after a ~20 s quiet period per farmer
    W->>WA: download media by id
    W->>W: photo checks, speech-to-text, agent
    W->>WA: send reply text (card as formatted text)
```

- **Idempotency:** WhatsApp can deliver the same message more than once. Store the message id and ignore repeats.
- **Cards on WhatsApp:** send the reply, then the card as one formatted text message (title, steps, treatment, safety). Keep each under the provider's length limit.
- **Expert answers later:** if the farmer's last message is outside the free-reply window, send an approved template first.

## OpenAPI excerpt

```yaml
paths:
  /api/chat:
    post:
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                conversation_id: { type: string, nullable: true }
                message: { type: string, maxLength: 2000 }
                images:
                  type: array
                  maxItems: 3
                  items: { type: string, description: "base64 or data URL; JPEG, PNG or WebP" }
      responses:
        "200": { description: Reply and advice cards }
        "422": { description: No content, or a photo that can't be used }
  /api/cases/{case_id}/review:
    post:
      requestBody:
        content:
          application/json:
            schema:
              type: object
              required: [note]
              properties:
                note: { type: string, minLength: 1, maxLength: 2000 }
      responses:
        "200": { description: Case reviewed }
        "409": { description: Case is not waiting for an expert }
```

## MVP endpoints

| Method | Path | In the MVP |
|---|---|---|
| `GET` | `/health` | Model name, number of crops and problems |
| `GET` | `/api/guide` | ✅ |
| `POST` | `/api/chat` | ✅ |
| `GET` | `/api/conversations/{id}/cases` | ✅ |
| `GET` | `/api/cases`, `/api/cases/{id}` | ✅ (no login) |
| `POST` | `/api/cases/{id}/review` | ✅ (no login) |
| `GET` | `/api/photos/{id}` | ✅ (no login) |
| `GET` | `/` | Demo page |
| — | WhatsApp webhook, auth, partner API | Designed above, not built |
