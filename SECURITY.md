# Security Policy

## Reporting a vulnerability

**Please do not report security problems in public issues, discussions or pull requests.**

Report them privately through GitHub: open the **Security** tab of this repository and click **Report a vulnerability**. Include:

- which blueprint or MVP is affected, and the file(s)
- what an attacker could do
- steps to reproduce, or a minimal proof of concept
- a suggested fix, if you have one

We aim to acknowledge reports within 3 business days and to share a plan within 10 business days. We will credit you in the fix unless you prefer to stay anonymous.

> Maintainers: turn on **Settings → Code security → Private vulnerability reporting** so the button above is available.

## Supported versions

Only the latest version on the `main` branch is supported. Fixes are not backported.

## What is in scope

- Vulnerabilities in MVP code that go beyond the known limitations below, for example: one customer reading another customer's data through the agent, bypassing the refund policy or identity checks, getting a ledger entry past the Shop Credit Ledger's rules (limits, overpayment, confirmation), getting treatment or dose advice past the Farmer Crop Advisor's rules (confidence gate, expert-only problems, dose filter), photo metadata (such as GPS location) surviving the Farmer Crop Advisor's photo cleaning, getting a source or quote that was never fetched past the Deep Research evidence check, Deep Research spending on searches before a plan is approved or beyond its budgets, code execution, or leaking secrets.
- Unsafe advice in the blueprint documents that would lead readers to build something insecure.
- Vulnerable dependency versions pinned in an MVP.

## Known limitations (by design)

The MVPs are **not production-ready** ([DISCLAIMER.md](DISCLAIMER.md)). These gaps are known and expected, so please don't report them as vulnerabilities:

| Limitation | Example |
|---|---|
| No authentication or roles | The Customer Support MVP's `/api/tickets` endpoint (human agent queue), the Code Review Bot MVP's `/api/reviews` endpoint (every saved review, with its redacted diff), every Shop Credit Ledger MVP endpoint (anyone can read customer names, phone numbers and balances, and confirm or reject entries), and the Farmer Crop Advisor MVP's expert queue, case and photo endpoints (anyone can see every farmer's photos and messages, and answer cases as an "expert"), every Deep Research MVP endpoint (anyone can read every report and researcher transcript, and start research that spends your API credits), every Meeting Assistant MVP endpoint (anyone can upload recordings, read every transcript and set of minutes, edit action items and delete meetings), and every Freelancer Assistant MVP endpoint (anyone can read and change the freelancer's profile, read every job post and proposal, and start analyses that spend your API credits) are open to anyone who can reach the server. Every Docs Generator MVP endpoint is open too: anyone can upload or link a repository, read every stored repository copy and draft, and start generations that spend your API credits. Every Voice Receptionist MVP endpoint is open too: anyone can start calls that spend your API credits, and read every call transcript, booking (with names, phone numbers and cars) and callback. |
| Code, text and photos are sent to a third-party model API | The Code Review Bot MVP sends every submitted diff to the Claude API. Its secret redaction is a handful of regular expressions, not a complete secret scanner. The Farmer Crop Advisor MVP sends farmers' photos (after removing their metadata) to the Claude API. The Deep Research MVP sends research questions to the Claude API, which turns them into web searches (the queries go to a search provider) and fetches pages from the sites it finds. The Meeting Assistant MVP transcribes audio on your own machine, then sends the whole transcript (every name and everything said) to the Claude API; the first transcription downloads a speech-to-text model from Hugging Face. The Freelancer Assistant MVP sends each pasted job post and the freelancer's whole profile (name, skills, rates, portfolio and links) to the Claude API. The Docs Generator MVP sends repository text to the Claude API after leaving out `.env` files and redacting known secret formats; the patterns are a starting point, not a complete scanner. With `DOCS_ALLOW_GITHUB=true` the server downloads public repositories from GitHub. The Voice Receptionist MVP transcribes voice clips on your own machine and sends the call text (including callers' names and phone numbers) to the Claude API; the first transcription downloads a speech-to-text model from Hugging Face. |
| Advice quality is not validated | The Farmer Crop Advisor MVP's crop guide is sample text that no agronomist has reviewed, and the model's diagnoses have not been measured on real crop photos. Its dose filter is a regular expression, not a guarantee. The Deep Research MVP's evidence check proves that a quote is on a fetched page, not that the page is right or that the quote supports the sentence citing it; quotes from PDFs are not checked at all |
| No rate limiting or abuse protection | Anyone who can reach the server can send unlimited messages, which spends your API credits |
| Local SQLite storage, no encryption at rest, no backups | Conversations and tickets sit in a local file. The Shop Credit Ledger MVP's ledger has no backup, so it must not be anyone's only record of money owed. The Farmer Crop Advisor MVP keeps photos in the same SQLite file with no retention limit. The Deep Research MVP keeps every researcher's transcript, including the full text of fetched pages, with no retention limit. The Meeting Assistant MVP keeps every transcript with no retention limit; uploaded audio is deleted once it is transcribed, unless `MEETING_KEEP_AUDIO=true`. The Freelancer Assistant MVP keeps the profile, every job post, proposal and follow-up until you delete the job. The Docs Generator MVP keeps a copy of every repository you document, with its drafts, until you delete the project. The Voice Receptionist MVP keeps every call transcript, booking and callback with no retention limit; voice clips are deleted after transcription unless `RECEPTION_KEEP_AUDIO=true`. |
| No PII redaction in logs or storage | Customer emails, in the Shop Credit Ledger MVP customer names and phone numbers, in the Farmer Crop Advisor MVP farmers' messages and photos (which can show people and places), and in the Deep Research MVP research questions (which can be about health, legal or business matters), in the Meeting Assistant MVP everything said in a meeting, and in the Freelancer Assistant MVP the freelancer's profile and clients' job posts (which can include names and contact details), are stored as plain data. The Docs Generator MVP stores repository copies as they are, so any names, emails or secrets the redaction misses stay in the database. The Voice Receptionist MVP stores callers' names, phone numbers and everything they said as plain data. |
| Not hardened for the public internet | No TLS termination, security headers or CSRF protection |

This is why the Docker setup binds the MVP to `127.0.0.1` (your own machine) only. **Do not expose an MVP to the internet or use it with real customer data.**

## Before you build a real product from a blueprint

Use this as a starting checklist, not a complete list:

- [ ] Authentication for staff areas; signed tokens for customer identity; role-based access
- [ ] Tenant isolation enforced in the database (for example PostgreSQL row-level security), not only in application code
- [ ] Rate limits per IP, per customer and per tenant; message size limits
- [ ] A spending limit on your Claude API account and alerts on unusual usage
- [ ] Secrets in a secrets manager, never in code or images; rotate keys regularly
- [ ] TLS everywhere; security headers; CORS limited to known origins
- [ ] PII handling: minimise what you store, redact logs, set retention periods, support deletion requests
- [ ] Prompt-injection testing: malicious text in customer messages, documents and tool data
- [ ] Every money-moving or data-changing tool enforces its policy in code, with an audit log
- [ ] Dependency scanning (for example Dependabot) and regular updates
- [ ] Backups and a tested restore
- [ ] An independent security review before launch

## If you leak an API key

1. Revoke the key immediately in the provider's console and create a new one.
2. Check usage for anything unexpected.
3. Remove the key from git history (deleting the file is not enough) and force-push, or treat the repository as compromised.

Never commit `.env` files. The repository's `.gitignore` excludes them.
