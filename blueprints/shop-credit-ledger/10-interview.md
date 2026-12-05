# 10. Interview Questions

System design questions based on this blueprint. Try answering before you read the model answer.

---

**1. Design a ledger app where a shopkeeper records credit by sending messages like "Gave Ahmed 500 of groceries". What are the main components?**

An input channel (web chat, then WhatsApp with a webhook and a per-shop queue), an LLM agent that turns the message into tool calls, a rules layer that decides whether each write is allowed, and an append-only ledger in PostgreSQL. Balances are computed from the ledger, not stored by the model. Large entries wait for the shopkeeper's confirmation, and reminders are drafts the shopkeeper sends. The key split: the model understands language; the code owns money.

---

**2. Why shouldn't the model calculate balances, even though it can add numbers?**

Because "usually right" isn't good enough for money, and errors are silent: a reply saying Rs 1,650 when the truth is Rs 1,560 looks perfectly confident. Balances come from `SUM(delta)` in the database, the tool returns them, and the prompt says to repeat only tool numbers. An eval checks that every number in a reply matches the database.

---

**3. How do you handle corrections without letting anyone rewrite history?**

Entries are immutable. A correction is a new `reversal` entry with `delta = -original.delta` and a pointer to the original. The balance is still `SUM(delta)`, the history shows both rows, and a partial unique index guarantees an entry is reversed at most once. The only mutable field is `status`, and only from `pending` to `confirmed` or `rejected`.

---

**4. Two customers are called Ahmed. The shopkeeper writes "Ahmed paid 300". What should happen, and how do you make sure it does?**

Nothing should be written; the agent should ask which Ahmed. Make it structural: `find_customer` returns every fuzzy match and its result text says "ask which one", the prompt says never to write when there are several matches, and the eval set has a bucket of ambiguous names that must score 100%. Store a `label` ("milkman") so the question is easy to answer.

---

**5. The network drops after an entry is saved, and the shopkeeper sends the same message again. How do you avoid charging the customer twice?**

Two layers. For WhatsApp, store the provider's `message_id` with a unique constraint, so a retried webhook is ignored. For a human resend (new message, same text), the rules flag the same customer, kind and amount within a short window and the agent asks before saving with `allow_duplicate=true`. You can't get exactly-once delivery across a phone network, so you detect and ask.

---

**6. Large amounts need the shopkeeper's confirmation. Two pending payments of Rs 3,000 exist for a customer who owes Rs 5,000. What can go wrong?**

Each one passed the overpayment check alone, but confirming both would make the balance negative. Re-check the rules at confirm time against the current balance, inside a transaction that locks the customer row. The MVP returns `409` for the second confirmation.

---

**7. The product will sell for about Rs 500 a month. Walk through the cost.**

Measure tokens per message (here ~12,000 input, mostly cached, and ~750 output over 3 calls). On the top model that's about 3 cents a message, or thousands of rupees a month for a busy shop, which doesn't work. Levers in order: caching, fewer calls per message (resolve unique names in code), short daily conversations, lower effort, a code fast path for the most common message shape, then a cheaper model chosen by evals, with hard cases routed to a stronger model. Judge by cost per correctly recorded entry.

---

**8. How would you add voice notes, and what new risks come with them?**

Download and store the audio, transcribe with a speech-to-text model that handles the shopkeeper's language, and pass the transcript to the same agent marked as a transcript. Numbers are the main risk ("fifteen" vs "fifty"), so echo the transcript and amount in the reply, use a lower confirmation threshold for voice entries, keep the transcript for audit, and evaluate voice accuracy separately from typed accuracy.

---

**9. Should the app send payment reminders to customers automatically?**

Not by default. Asking for money is socially sensitive, the shop owns the relationship, and WhatsApp requires opt-in and approved templates for business-initiated messages. Start with drafts the shopkeeper sends from their own WhatsApp, with the amount from the database and a cooldown. Automatic sending can come later per customer, with recorded opt-in and an easy way to stop.

---

**10. How do you keep one shop from ever seeing another shop's customers?**

`shop_id` on every table, PostgreSQL row-level security with a policy on `current_setting('app.shop_id')`, set once per transaction from the authenticated session, and a test that queries as shop A and proves shop B's rows are invisible. The agent's tools never accept a `shop_id` from the model; it comes from the session.
