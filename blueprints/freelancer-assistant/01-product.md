# 1. Product

> A freelancer's assistant for the slow, repetitive part of finding work: deciding which job posts are worth answering, writing a proposal that is specific and true, and remembering to follow up. It never applies, bids or messages on the freelancer's behalf.

## Who uses it

| User | Situation | What they need |
|---|---|---|
| **New freelancer** | First months on Upwork or Fiverr, few reviews, applying to everything | Help spotting scams and lowball offers, and a proposal that doesn't sound like a template |
| **Established freelancer** | Steady work, applies to a few good posts a week | A fast first read of each post, a draft that cites the right projects, follow-ups that don't slip |
| **Night-shift freelancer in Pakistan** | Works 2pm–11pm or later for clients in the US, UK or Australia | A clear answer to "do my hours really overlap with theirs?", including daylight saving changes |
| **Small agency (2–10 people)** | Shares job leads in a group chat and decides who applies | Shared profiles per member, one pipeline, a view of what was sent and what was won (full product) |
| **Student or career switcher** | Building a portfolio, applying for small fixed-price jobs | Honest feedback on missing skills, and how to say "I haven't used Twilio yet" without losing the job |

The product works for one side only: **the freelancer**. It answers "is this job worth my time?" for one person. It never ranks or screens freelancers for a client; that is a different product with different fairness and legal duties.

## Core features

### For the freelancer

| Feature | What it does |
|---|---|
| Profile | Skills, portfolio items, years of experience, rate floor (hourly and fixed), working hours and time zone, links, and a "won't take" list. Every skill and item gets an ID the AI cites |
| Job analysis | Paste a post (or send it from the browser extension). One Claude call extracts the requirements, budget, required hours, client questions and red flags, each with a quote from the post |
| Fit score | 0–100, calculated by code from checked facts: skills (50), budget against your floor (25), working-hours overlap (15), deal-breakers (10). Each part shows its points and the reason |
| Scam and red flag warnings | Off-platform contact, upfront fees, ID or bank detail requests, unpaid "samples", instructions aimed at AI tools. Found by code rules and by the AI; only quotes from the post count |
| Proposal draft | In the post's language, opening with the client's problem, citing 1–3 of your real projects, answering the client's questions, honest about missing skills. No price in the text |
| Proposal checks | Run on the draft and after every edit: invented links, overstated years, placeholders like `[Client Name]`, a missing phrase the client asked for, too long. Blocking problems stop "mark as sent" |
| Bid guidance | When the client's budget reaches your floor: a range from your floor (or their minimum) to their maximum. You type the bid into the platform yourself |
| Pipeline | New → sent → replied → won or lost, or skipped. Every job keeps its post, analysis and the proposal you sent |
| Follow-up reminders | When you mark a proposal sent: reminders after 3 and 7 days by default, moved off weekends. Claude drafts each one; you edit, send and tick it off. A reply cancels the rest |
| Explanations in your language | The "why this score" text in English by default, or in another language such as Urdu. The proposal always follows the language of the post, because the client reads it |

### For agencies and power users (full product)

| Feature | What it does |
|---|---|
| Team workspace | Several member profiles, shared leads, "who applies to this?" assignment |
| Saved searches and alerts | The browser extension saves posts as you browse; a daily digest lists the strong fits |
| Outcome stats | Reply rate and win rate by platform, by fit label and by how much you edited the draft |
| Proposal library | Your past proposals that won, searchable, to reuse good paragraphs |
| Calendar export | Follow-up reminders as an ICS feed in Google Calendar or Outlook |

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| New freelancer | see "avoid" on a post that asks for a registration fee | I don't lose money to a scam |
| Freelancer | see why a job scored 58, part by part | I can decide myself instead of trusting a number |
| Freelancer | have the draft cite only my real projects | I never claim something I can't back up in an interview |
| Freelancer | be told the client asked for the word "Physio" at the start | my proposal isn't filtered out by a client who checks |
| Night-shift freelancer | know how many of the client's working hours I overlap | I don't promise availability I can't keep |
| Freelancer | get a reminder on Monday, not Sunday, to follow up | my follow-up arrives when the client is at work |
| Freelancer | mark "client replied" and have the reminders stop | I never nudge someone who already answered |
| Agency owner | see which member sent what, and what was won | we stop sending two proposals to the same client |
| Freelancer | delete a job and everything about it | posts and drafts don't stay around longer than I want |

## MVP vs full product

| Area | MVP (`mvp/`) | Full product |
|---|---|---|
| Users | One freelancer, no login | Accounts, agency workspaces, roles |
| Getting posts in | Paste the text | Paste, browser extension "send to assistant", email forwarding of job alerts |
| Analysis | One Opus 5.5 call per post | Cheap triage for every post, full analysis and draft only for posts you choose ([07-cost.md](07-cost.md#how-to-bring-cost-down)) |
| Checks | Quotes, evidence, money, hours, scam rules, proposal rules | Same, plus currency conversion, per-platform rules, a client history check |
| Follow-ups | Reminders listed in the app | Email or push notifications, calendar feed |
| Profile | JSON in a text box | A form, import from a CV or portfolio page, versions |
| Outcomes | Stage per job | Stats, the proposal library, eval data from edits |

## Out of scope, by design

| Not included | Why |
|---|---|
| Auto-apply, auto-bid, or sending messages for the freelancer | It breaks the terms of service of most freelance platforms and gets accounts closed. It also removes the human check on every claim. The app copies text to the clipboard; the freelancer pastes and sends it |
| Scraping job boards or logging in to a platform as the user | Same terms-of-service problem, plus stored platform passwords. Posts come in through paste, a browser extension acting on a page the user opened, or job alert emails the user forwards |
| Ranking freelancers for clients, or screening applicants | That is a hiring product, with fairness and discrimination duties this design doesn't cover. This assistant only judges jobs for one freelancer |
| Inventing or "improving" experience | The draft may only claim what the profile says. A false claim can cost the freelancer the contract, a review and the account |
| Writing reviews or testimonials | Fake reviews are fraud on every platform |
| Negotiating price with the client | The assistant suggests a range from the freelancer's own floor; the freelancer decides and talks to the client |
| Guaranteed scam detection | Rules and the model catch common patterns, not all of them. The product says so, every time |

## Market and positioning

| Alternative | Strength | Weakness this product addresses |
|---|---|---|
| A general chatbot ("write me a proposal for this job") | Free, flexible | No memory of your profile, invents experience, no scam checks, no tracking, no follow-ups |
| Proposal template tools | Fast | Generic text that clients recognise; no fit judgement |
| Auto-bidding tools | Volume | Against platform rules; accounts get closed; low reply rates |
| Spreadsheets and phone reminders | Full control | Manual, easy to forget, no help with reading posts |
| Freelancer communities and mentors | Real experience | Not available for every post at 1am |

Positioning: **"An honest second opinion on every job post, and a first draft you'd actually send."** The differences that matter are the profile-grounded claims, the scam warnings, and the time zone check for night-shift work, which matter for the large freelancer community in Pakistan.

## Monetization

| Plan | Price (example) | Includes |
|---|---|---|
| Free | $0 | 30 quick triages and 5 full analyses with proposal drafts per month; reminders |
| Pro | ~$5 per month, priced in rupees locally | 300 triages, 60 full analyses, follow-up drafts, the browser extension, outcome stats |
| Team | ~$4 per member per month (minimum 3) | Pro for every member, shared leads, assignment, team stats |

Why this shape: freelancers in Pakistan are price-sensitive and many are early in their careers, so the entry plan must be cheap and the free tier useful. A quick triage costs a fraction of a cent on Haiku 5.5, and a full analysis a few cents, so plans are limited by full analyses, not by triages ([07-cost.md](07-cost.md)). Local payment methods (cards, mobile wallets) matter more than the exact price.

## Success metrics

| Metric | Target (example) | Why it matters |
|---|---|---|
| Reply rate on proposals sent | Higher than the user's own rate before using the product | The product exists to win replies, not to produce text |
| Share of drafts sent with light edits | > 60% | The draft is useful as a start, and the user still reviews it |
| Proposals sent with a blocking flag | 0 (blocked by code) | No invented links or years ever reach a client |
| Scam posts marked "avoid" | > 95% of a labelled scam set | The main safety promise |
| Real jobs wrongly marked "avoid" | < 2% | A false "avoid" costs a real opportunity |
| Follow-ups done or skipped on time | > 80% of reminders | Reminders that are ignored are noise |
| Time from paste to readable analysis | < 30 seconds | The user is triaging many posts in a row |
