# 5. API

## Endpoint groups and their auth

| Group | Who calls it | Auth |
|---|---|---|
| Shopkeeper API (`/api/...`) | The web app / PWA | Phone-number login with OTP → short-lived session token; every request scoped to one shop |
| WhatsApp webhook (`/webhooks/whatsapp`) | The WhatsApp Business API provider | Signature check on the raw body (e.g. HMAC with the app secret) |
| Customer view (`/k/{token}`) | A customer opening a link | Long random, revocable token per customer; read-only |
| Admin (`/admin/...`) | Your support team | Staff SSO, audit logged |

## Shopkeeper API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/chat` | Send a message (text) to the ledger agent |
| `POST` | `/api/voice` | Upload a voice note; returns the transcript and the agent's reply |
| `GET` | `/api/customers` | Customers with balances, `?owing=true`, `?sort=oldest_unpaid` |
| `GET` | `/api/customers/{id}/entries` | One customer's ledger, paginated |
| `GET` | `/api/pending` | Entries waiting for confirmation |
| `POST` | `/api/entries/{id}/confirm` | Confirm a pending entry (owner only) |
| `POST` | `/api/entries/{id}/reject` | Reject a pending entry (owner only) |
| `POST` | `/api/reminders/{id}/send` | Send an approved reminder through WhatsApp (full product) |
| `GET` | `/api/exports/statement?customer_id=&month=` | PDF statement |

### `POST /api/chat`

```json
// request
{ "conversation_id": "conv_8f2c...", "message": "Ahmed paid back 300" }

// response
{
  "conversation_id": "conv_8f2c...",
  "reply": "Which Ahmed? Ahmed Raza (street 3) or Ahmed (milkman)?",
  "entry_ids": [],
  "pending_entry_ids": [],
  "reminders": [],
  "usage": { "input_tokens": 4100, "output_tokens": 95, "cache_read_input_tokens": 3600 }
}
```

`reminders` items carry `customer_id`, `customer_name`, `text` and `whatsapp_url` (a `wa.me` link the shopkeeper taps to send from their own WhatsApp).

### Confirm

```http
POST /api/entries/E-7C21AB/confirm
```

```json
{ "entry_id": "E-7C21AB", "status": "confirmed", "balance": 15000 }
```

`409 Conflict` if the entry is no longer pending, or if confirming it would make the balance negative (two pending payments that together exceed the balance).

## Errors

| Status | When | Body `detail` |
|---|---|---|
| 400 / 422 | Empty or too-long message, bad IDs | Validation message |
| 401 / 403 | Not logged in; staff trying an owner action | — |
| 404 | Unknown conversation, customer or entry | — |
| 409 | Confirm/reject on an entry already decided | "Entry is already confirmed" |
| 502 | Claude API error or unreachable | "Claude API error (529). Please try again." |
| 503 | Rate limited | "We are busy right now. Please try again in a moment." |

Ledger rule refusals are **not** HTTP errors. "Payment is more than the balance" is a normal reply from the agent, because the shopkeeper needs to read it in the chat.

## WhatsApp webhook

```mermaid
sequenceDiagram
    participant P as WhatsApp provider
    participant W as /webhooks/whatsapp
    participant Q as Queue
    P->>W: POST (message or voice note)
    W->>W: verify signature, ignore duplicate message_id
    W->>Q: enqueue per shop
    W-->>P: 200 within a few seconds
    Q-->>P: reply sent later through the send-message API
```

Rules:

- Return `200` fast and process in the background. Providers retry slow or failed webhooks, which is why `message_id` must be idempotent.
- Only accept messages from the shop's registered numbers. A message from an unknown number gets a sign-up reply, never access to a ledger.
- Replies within the 24-hour customer-service window are free-form. **Reminders to customers are business-initiated** and need a pre-approved message template and the customer's opt-in.

## Customer view

`GET /k/{token}` returns a small read-only page: the customer's entries and balance, in the customer's language, and a "This entry is wrong" button that flags an entry for the shopkeeper. The token identifies exactly one customer of one shop; rotating it revokes old links.

## OpenAPI excerpt

```yaml
paths:
  /api/chat:
    post:
      summary: Send a message to the ledger agent
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              required: [message]
              properties:
                conversation_id: { type: string, nullable: true }
                message: { type: string, minLength: 1, maxLength: 2000 }
      responses:
        "200":
          description: Agent reply and what changed
          content:
            application/json:
              schema:
                type: object
                properties:
                  conversation_id: { type: string }
                  reply: { type: string }
                  entry_ids: { type: array, items: { type: string } }
                  pending_entry_ids: { type: array, items: { type: string } }
                  reminders:
                    type: array
                    items:
                      type: object
                      properties:
                        customer_id: { type: string }
                        customer_name: { type: string }
                        text: { type: string }
                        whatsapp_url: { type: string, nullable: true }
```

## MVP endpoints

The MVP implements `/api/chat`, `/api/customers`, `/api/customers/{id}/entries`, `/api/pending`, confirm, reject and `/health`, **with no authentication at all**. Anyone who can reach the server can read and change the ledger. That is why Docker binds it to `127.0.0.1` only. See [SECURITY.md](../../SECURITY.md).
