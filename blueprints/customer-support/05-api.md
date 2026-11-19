# 5. API

Three groups of endpoints, each with its own authentication:

| Group | Used by | Auth |
|---|---|---|
| **Public API** | Chat widget on the store's site | Tenant's public widget key + optional signed customer token |
| **Webhooks** | Email provider, WhatsApp provider, store | Signature check per provider |
| **Staff API** | Agent inbox, admin dashboard | Session (JWT) + role checks |

All endpoints are tenant-scoped. The tenant comes from the widget key, the webhook URL or the staff session, never from a field the caller can freely set.

## Public API (widget)

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/conversations` | Start a conversation; returns `conversation_id` and greeting |
| `POST` | `/v1/conversations/{id}/messages` | Send a customer message; **response is a Server-Sent Events stream** |
| `GET` | `/v1/conversations/{id}/messages` | Customer-visible history (text and sources only, never tool calls) |
| `POST` | `/v1/conversations/{id}/feedback` | Thumbs up/down or 1–5 rating |
| `POST` | `/v1/conversations/{id}/handoff` | "Talk to a person" button |

### Headers

```http
X-Widget-Key: pk_live_9b1c...          # identifies the tenant (public, not a secret)
X-Customer-Token: eyJhbGciOi...        # optional: signed by the store's backend for logged-in customers
Idempotency-Key: 3f2c1a9e-...          # same key = same message; safe to retry after a network error
```

The **customer token** is a short-lived JWT the store's own backend signs with a secret shared with us, containing the customer's ID and email. With it, the agent can look up that customer's orders without asking for an email, and a customer can never look up someone else's orders.

### Streaming response

`POST /v1/conversations/{id}/messages` with `{"text": "Where is my order?"}` returns `text/event-stream`:

```text
event: status
data: {"message": "Checking your order..."}

event: text_delta
data: {"text": "Your order ACM-10002 "}

event: text_delta
data: {"text": "shipped yesterday with FastShip."}

event: sources
data: {"sources": [{"title": "Shipping > Tracking your order", "url": "https://help.acme.test/shipping#tracking"}]}

event: handoff
data: {"ticket_id": "T-4F2A9C", "message": "A team member will reply by email."}

event: done
data: {"message_id": 1842, "usage": {"input_tokens": 5120, "output_tokens": 210}}
```

- `status` events are sent while tools run, so the customer sees progress instead of silence.
- `sources` arrives after the text, built from the citations in Claude's response.
- `handoff` only appears when a ticket was created.
- Usage numbers are for internal dashboards; hide them from customers in production.

On the server, use the SDK's streaming helper (`client.beta.messages.stream(...)`) and forward text deltas as they arrive. When streaming with your own tools, set `eager_input_streaming: true` on each tool so tool inputs stream too, and validate each parsed input against its schema before running the tool.

### Errors

```json
{"error": {"code": "rate_limited", "message": "Too many messages. Please wait a moment."}}
```

| HTTP | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Empty or too-long message (limit: 4,000 characters) |
| 401 | `invalid_widget_key` / `invalid_customer_token` | Bad or expired credentials |
| 404 | `not_found` | Unknown conversation (or belongs to another tenant: same answer) |
| 429 | `rate_limited` | Per-IP, per-customer or per-tenant limit hit |
| 503 | `ai_unavailable` | Claude API down or rate-limited after retries; the widget offers "leave a message" |

## Webhooks

| Method | Path | Source | Verification |
|---|---|---|---|
| `POST` | `/webhooks/email/{tenant_slug}` | Inbound email provider | Provider signature header |
| `GET` | `/webhooks/whatsapp` | WhatsApp provider (setup challenge) | Verify token |
| `POST` | `/webhooks/whatsapp` | WhatsApp provider (messages, delivery status) | Provider signature header |
| `POST` | `/webhooks/store/{integration_id}` | Store (order updated, refund executed) | Store's webhook signature |

Webhook handlers **only validate and enqueue**; a worker runs the agent and sends the reply. Providers retry on slow responses, so handlers must return quickly and be idempotent (deduplicate on the provider's message ID).

## Staff API

### Inbox (role: `agent` and above)

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/tickets?status=open&priority=high` | Ticket queue |
| `GET` | `/v1/tickets/{id}` | Ticket with summary, customer, order, transcript |
| `POST` | `/v1/tickets/{id}/assign` | Assign to self or a teammate |
| `POST` | `/v1/tickets/{id}/resolve` | Close with a resolution note |
| `POST` | `/v1/conversations/{id}/takeover` | Human takes over; the AI stops replying |
| `POST` | `/v1/conversations/{id}/release` | Hand back to the AI |
| `POST` | `/v1/conversations/{id}/reply` | Human reply (sent on the conversation's channel) |
| `POST` | `/v1/conversations/{id}/draft` | Ask the AI for a draft reply (agent-assist) |
| `POST` | `/v1/refund-requests/{id}/approve` | Approve a pending refund (executes it in the store) |
| `POST` | `/v1/refund-requests/{id}/reject` | Reject with a reason the customer will see |

### Admin (role: `manager` / `admin`)

| Method | Path | Purpose |
|---|---|---|
| `GET` `POST` `DELETE` | `/v1/kb/sources` | Manage knowledge sources |
| `POST` | `/v1/kb/sources/{id}/sync` | Re-sync now |
| `GET` | `/v1/kb/gaps` | Unanswered questions grouped by topic |
| `GET` | `/v1/policies` | Current policy |
| `PUT` | `/v1/policies` | Save a new policy **version** (old versions are kept) |
| `GET` | `/v1/analytics/summary?from=…&to=…` | Resolution rate, handoffs by reason, CSAT, cost |
| `GET` | `/v1/conversations/{id}/transcript` | Full transcript including tool calls (for review) |
| `GET` `POST` `DELETE` | `/v1/integrations` | Store, email, WhatsApp connections (admin only) |
| `GET` `POST` `DELETE` | `/v1/users` | Team members and roles (admin only) |

## OpenAPI excerpt

```yaml
paths:
  /v1/conversations/{id}/messages:
    post:
      summary: Send a customer message (streams the reply)
      parameters:
        - { name: id, in: path, required: true, schema: { type: string, format: uuid } }
        - { name: X-Widget-Key, in: header, required: true, schema: { type: string } }
        - { name: Idempotency-Key, in: header, required: false, schema: { type: string } }
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              required: [text]
              properties:
                text: { type: string, minLength: 1, maxLength: 4000 }
      responses:
        "200":
          description: Server-Sent Events stream (status, text_delta, sources, handoff, done)
          content:
            text/event-stream: {}
        "429": { description: Rate limited }
```

## MVP endpoints

The MVP ([`mvp/app/main.py`](mvp/app/main.py)) keeps it minimal and has **no authentication** ([SECURITY.md](../../SECURITY.md)):

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/chat` | `{conversation_id?, message}` → `{conversation_id, reply, citations, ticket_ids, escalated, usage}` (not streamed) |
| `GET` | `/api/tickets` | All tickets (the human agent queue) |
| `GET` | `/health` | Status, model, number of knowledge base sections |
| `GET` | `/` | Demo chat page |

Interactive docs are at `/docs` while the MVP runs.
