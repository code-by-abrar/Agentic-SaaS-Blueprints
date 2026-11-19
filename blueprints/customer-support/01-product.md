# 1. Product

## Who uses it

| User | Goal | Where they work |
|---|---|---|
| **Customer** | Get an answer or a fix fast, any time | Chat widget on the store's website, email, WhatsApp |
| **Human support agent** | Handle only the cases that need a person, with full context | Agent inbox (web app) |
| **Support manager** | Keep answers correct, see what customers ask, tune policies | Admin dashboard |
| **Business owner / admin** | Set up the product, connect the store, pay | Admin dashboard, billing |

## Core features

### For customers
- Chat in the widget, by email, or on WhatsApp, in their own language (English, Urdu, Roman Urdu and others)
- Answers with a visible source ("From: Returns > Return window")
- Order status and tracking after a simple identity check (order ID + email, or a signed-in session)
- Refunds and cancellations inside the store's policy, without waiting for a person
- A clear path to a human at any time ("talk to a person" always works)

### For human agents
- **Inbox of handed-off conversations**, each with an AI-written summary, the customer's details, the order, and the reason for handoff
- **Take over** a live chat, or reply by email
- **Draft replies** written by the agent for the human to edit and send (agent-assist mode)
- One-click actions: approve a pending refund, resend an invoice, close the ticket

### For support managers
- **Knowledge base management:** add help center URLs, upload PDFs/Markdown, see when each source was last synced
- **Gaps report:** questions the agent couldn't answer from the knowledge base, grouped by topic. This is the to-do list for new help articles
- **Policies and limits:** refund auto-approve limit, return window, which topics always go to a human
- **Analytics:** conversations, resolution rate, handoff rate and reasons, customer satisfaction (CSAT), cost per conversation
- **Conversation review:** read any conversation with every tool call shown

### For admins
- Connect the store (Shopify, WooCommerce, or a custom REST API), email inbox and WhatsApp number
- Brand the widget (name, colors, greeting), set office hours for live handoff
- Team members and roles, billing, API keys

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| Customer | ask "where is my order?" at 11 PM | I don't wait until morning |
| Customer | see where an answer came from | I can trust it |
| Customer | reach a person when the bot can't help | I'm never stuck in a loop |
| Human agent | get a summary when a chat is handed to me | I don't ask the customer to repeat everything |
| Human agent | approve or reject pending refunds in one click | high-value refunds stay under control |
| Support manager | see which questions the agent couldn't answer | I know which help articles to write next |
| Support manager | change the refund limit without a code deploy | policy changes are fast |
| Owner | see cost per conversation | I know the product pays for itself |

## MVP vs full product

| Feature | MVP (`mvp/`) | Full product |
|---|---|---|
| Web chat | ✅ simple page | Embeddable widget (one `<script>` tag), streaming replies |
| Help center answers with sources | ✅ Markdown files, BM25 | URL crawler, PDF/Doc upload, hybrid search, auto re-sync |
| Order status with identity check | ✅ sample SQLite orders | Store integrations (Shopify, WooCommerce, custom API) |
| Refund policy in code | ✅ fixed limits from env | Per-tenant policy settings in the dashboard |
| Tickets for handoff | ✅ list view | Full agent inbox, live takeover, email replies, SLAs |
| Email and WhatsApp | ❌ | ✅ |
| Multiple companies (multi-tenant) | ❌ | ✅ with row-level security |
| Login and roles | ❌ | ✅ |
| Analytics and gaps report | ❌ (usage shown per reply) | ✅ |
| Evals | ❌ (unit tests only) | ✅ regression evals in CI |

## Market and positioning

- **Who buys:** online stores and service businesses with 200 to 20,000 support conversations a month and a small support team (1 to 10 people).
- **Existing options:** large helpdesk suites (for example Zendesk, Intercom, Freshdesk) sell AI add-ons, usually priced for bigger teams. Simple FAQ bots are cheap but can't take actions.
- **Where this design wins:**
  - **Actions with guardrails:** real order and refund tools, with policy enforced in code
  - **WhatsApp-first and multilingual,** including Urdu and Roman Urdu, for markets where customers don't use email
  - **Self-hostable / open core:** some businesses can't send customer data to a closed SaaS
  - **Transparent pricing:** cost per conversation is measured and shown

## Monetization

| Model | How it works | Good for |
|---|---|---|
| Per resolved conversation | Charge only when the agent resolves without a human | Easy to justify; aligns price with value |
| Volume plans | Monthly plans by conversation count (e.g. 500 / 2,000 / 10,000) | Predictable for small businesses |
| Seats for human agents | Add-on per human agent using the inbox | Teams that use the inbox heavily |

Whatever the model, keep the price per conversation comfortably above your LLM + infra cost per conversation ([07-cost.md](07-cost.md)).

## Success metrics

| Metric | What it tells you |
|---|---|
| **Resolution rate** | Share of conversations solved without a human. The headline number |
| **Correct handoff rate** | Of the handoffs, how many truly needed a person (too many = agent too timid; too few = risky) |
| **CSAT** | Thumbs up/down or 1–5 rating at the end of a chat |
| **First response time** | Should be seconds, 24/7 |
| **Unanswered-question rate** | Questions with no help center source. Falls as the knowledge base improves |
| **Cost per resolved conversation** | LLM + infra, compared to the price you charge |
