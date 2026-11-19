# 1. Product

## Who uses it

| User | What they need | What the product gives them |
|---|---|---|
| Team lead or project manager | Minutes without writing them, and tasks that don't get lost | Notes minutes after the meeting ends, with action items, owners and due dates |
| Small business owner (shop, agency, factory office) | A record of calls with staff, suppliers and clients, often in Urdu and English | Notes in English or Roman Urdu; accepts in-person recordings and WhatsApp voice notes |
| Freelancer or consultant | A recap to send the client after each call | A clean summary and decision list to export and send |
| Students (final year project group, society committee) | A record of group meetings and who does what | Free tier; action items per member |
| NGO or community committee | Formal minutes with a record of decisions | Decisions with the exact words that support them |
| Workspace admin (full product) | Control over who sees what and how long data is kept | Roles, retention rules, audit log, consent settings |

## Core features

### For people in the meeting

- **Bring any recording or transcript.** Upload audio or video files, or a transcript exported from Zoom, Microsoft Teams or Google Meet. In the full product, connect a calendar so a note-taking bot can join online meetings (it announces itself).
- **Notes in minutes:** a short summary, the topics discussed, decisions, action items and open questions.
- **Evidence for every item.** Each decision and action item links to the transcript segments it came from, with a quote. One click shows the moment in the transcript (and plays the audio, if the team keeps audio).
- **Review before sharing.** Accept, edit or reject each action item. Add the ones the AI missed. Items whose quote couldn't be found, or whose owner or date was cleared, are flagged.
- **Language choice.** Spoken English, Urdu or a mix of both. Notes in English, Roman Urdu or Urdu script. Quotes always stay in the words that were said.
- **Share and track (full product).** Send a recap email or Slack message, push accepted tasks to a task tracker (for example Jira, Trello or Asana), and see each person's open action items across meetings.
- **Search and ask (full product).** Search every meeting, or ask "When did we decide the launch date?" and get an answer with links to the transcript.

### For teams and admins (full product)

- Workspaces, members and roles. A meeting is visible only to the people invited to it, unless shared.
- Retention rules: delete audio after transcription (default), delete transcripts after N days, keep only approved minutes.
- A consent notice that the uploader must confirm, and a bot that announces itself when it joins a call.
- Audit log of who viewed, edited, shared or deleted a meeting. Usage and billing per workspace.

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| Team lead | upload last week's meeting recording and get action items with owners | I can send a follow-up without rewatching the call |
| Team lead | see the exact words behind each action item | I can trust it, or fix it, in seconds |
| Shop owner | send a WhatsApp voice note from a supplier call | I have a written record of the agreed price and delivery date |
| Reviewer | reject an action item nobody actually agreed to | the team doesn't get tasks that were never assigned |
| Reviewer | add a task the AI missed | the minutes are complete |
| Participant | see only meetings I was invited to | private conversations stay private |
| Freelancer | get the summary in English from a call held in Urdu | I can forward it to an international client |
| Admin | make audio auto-delete after transcription | we keep the least sensitive data possible |
| Admin | export or delete everything about one meeting | we can answer data requests and remove a recording made by mistake |
| Developer | receive a webhook when notes are ready | our own tools can pick up the accepted tasks |

## MVP vs full product

| Area | MVP (in `mvp/`) | Full product |
|---|---|---|
| Input | Upload audio/video, `.vtt`, `.srt` or `.txt` | Plus calendar-connected meeting bot, platform transcript import, mobile recording app |
| Speech-to-text | faster-whisper on the server's CPU, one job at a time | Worker pool on CPU or GPU, speaker labels, custom vocabulary (names, products) |
| Notes | One Claude call with structured output, checks in code | Same, plus long-meeting splitting, team glossary, templates per meeting type |
| Review | Accept, edit, reject, add items | Plus assign to workspace members, comments, approval before sharing |
| Output | Markdown export | Email and chat recaps, task tracker sync, PDF minutes |
| Search and Q&A | None | Full-text and semantic search, questions across meetings with citations |
| Accounts | None (local demo) | Workspaces, roles, SSO, audit log |
| Data | SQLite, local files | PostgreSQL, encrypted object storage, retention rules |

## Out of scope, by design

| Not doing | Why |
|---|---|
| Scoring or ranking people (talk time leaderboards, per-person sentiment, rating a candidate or a sales rep) | Notes should record what was said, not judge people. Scores like these are unreliable across accents and languages, can be unfair, and turn a note taker into a monitoring tool |
| Recording without consent, or a bot that joins silently | Illegal in many places and destroys trust. The bot always announces itself, and uploads require a consent confirmation |
| Acting on action items automatically (sending emails, changing tasks) without a person approving | A misheard sentence must not turn into a real-world action. The AI drafts; people send |

## Market and positioning

- **Meeting platforms now bundle AI notes** (Zoom, Microsoft Teams, Google Meet). They are convenient for meetings held on that platform, but they don't cover in-person meetings or voice notes, and they work best in English and a few major languages.
- **Standalone AI note takers** (for example Otter, Fireflies and Fathom) join calls across platforms and add search and integrations. Most process audio in their own cloud.
- **The gap this blueprint targets:**
  - Urdu, Roman Urdu and English mixed in one meeting, with notes in the language the team prefers.
  - In-person meetings and WhatsApp voice notes, not only video calls.
  - Privacy: audio stays on your own server, and only text goes to the LLM.
  - Trust: every action item is backed by a checked quote and approved by a person.
  - Local pricing for small businesses, schools and NGOs.

## Monetization

| Plan | Example price | Includes |
|---|---|---|
| Free | $0 | 3 hours of meetings per month, 30-day history |
| Pro | $8 per user per month (local pricing in PKR) | 20 hours per user per month, exports, task tracker sync |
| Team | $15 per user per month | Shared workspace, admin controls, retention rules, meeting bot |
| Self-hosted | Yearly licence | Everything on the customer's own servers, including speech-to-text |

A meeting hour costs roughly $0.10 to $0.25 in LLM tokens on Claude Opus 5.5, plus transcription compute ([07-cost.md](07-cost.md)), so a Pro user using their full 20 hours costs a few dollars a month. Most users won't use the full quota, which leaves room for the free tier.

## Success metrics

| Metric | Why it matters | Target to start with |
|---|---|---|
| Action items accepted without edits | The clearest sign the AI got it right | Over 70% |
| Action items rejected | Invented or wrong tasks | Under 10% |
| Items added by reviewers per meeting | Tasks the AI missed (a recall signal) | Under 1 |
| Quote check pass rate | How often the evidence is real | Over 95% |
| Time from upload to notes, per hour of audio | Users want notes before they forget the meeting | Under 10 minutes |
| Meetings reviewed within 24 hours | Whether notes are actually used | Over 60% |
| Weekly active teams, 8-week retention | Whether the product sticks | Track from launch |
