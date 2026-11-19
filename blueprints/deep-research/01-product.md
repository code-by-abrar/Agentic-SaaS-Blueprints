# 1. Product

## Who uses it

| User | Goal | Where they work |
|---|---|---|
| **Researcher / analyst** | A sourced answer to a question in minutes instead of hours | Web app, browser extension |
| **Student** | Background reading for an assignment or thesis, with sources they can check and cite | Web app |
| **Founder / product manager** | Quick market and competitor overviews, regulations, prices | Web app, Slack |
| **Journalist / content checker** | Find what primary sources say, and who disagrees | Web app |
| **Team admin** | Share reports, control spending, set source rules for the team | Admin dashboard |

## Core features

### For people asking questions
- Ask in plain language, in English, Urdu or Roman Urdu; the report comes back in the same language
- **Review the plan** before research starts: edit, add or remove sub-questions, see the assumptions the planner made ("Assuming Pakistan, 2022 to 2026")
- **Live progress:** which researcher is searching what, which pages it read
- **Report with numbered citations;** hover a number to see the exact quote, click to open the page
- **Evidence view:** every source, every quote taken from it, and whether the quote was found on the page
- **Limitations section** that says what the sources didn't cover and where they disagree
- Export to Markdown, PDF or Google Docs; share a read-only link
- **Follow-up questions** on a finished report ("go deeper on point 3") that reuse the evidence already collected

### For teams and admins
- **Source rules:** allowed and blocked domains per team (for example, only government and academic sites for a policy team)
- **Spending controls:** budget per report, monthly cap per user and per team, cost shown on every report
- **Shared library** of reports with search; private and team folders
- **Scheduled research:** re-run a question weekly and highlight what changed ("monitor this topic")

## User stories

| As a… | I want to… | So that… |
|---|---|---|
| Analyst | see and edit the plan before research runs | money isn't spent on the wrong question |
| Analyst | click any statement's citation and see the exact quote | I can check it in seconds |
| Student | get the report in Roman Urdu with English sources | I understand it and can still cite the originals |
| Founder | restrict research to official sources for a regulation question | I don't base decisions on blog posts |
| Team admin | set a maximum cost per report | one runaway job can't eat the monthly budget |
| Journalist | see where sources disagree | I don't report one side as fact |
| Anyone | know when the agent found nothing | I don't get a confident report built on nothing |

## MVP vs full product

| Feature | MVP (`mvp/`) | Full product |
|---|---|---|
| Plan with editable sub-questions | ✅ | ✅ plus clarifying questions before planning |
| Parallel researchers with web search and web fetch | ✅ threads in one process | ✅ job queue with separate workers |
| Evidence check (fetched URL + quote on page) | ✅ | ✅ plus PDF text extraction so PDF quotes are checked too |
| Cited report, evidence view | ✅ | ✅ |
| Live progress | ✅ polling every 2 seconds | Server-Sent Events stream |
| Budgets | ✅ fixed limits from env | Per-team budgets in money, with a cost estimate before start |
| Source rules (allowed / blocked domains) | ✅ one global setting | Per team and per report |
| Export | Markdown | Markdown, PDF, Google Docs, share links |
| Follow-up questions on a report | ❌ | ✅ |
| Scheduled / monitoring research | ❌ | ✅ |
| Login, teams, multi-tenant | ❌ | ✅ with row-level security |
| Evals | ❌ (unit tests only) | ✅ research-quality evals in CI |

## Market and positioning

- **Who buys:** analysts, consultants, students, small research and policy teams, product and strategy people. Usage is spiky (a few reports a day per user), and each report is worth a lot of human time.
- **Existing options:** the large AI assistants ship "deep research" modes; specialised tools exist for academic papers and for market research. They are good general tools but usually closed about *how* a statement was checked.
- **Where this design can win:**
  - **Verifiable by design:** every citation points to a quote that code found on the page; the evidence view shows it
  - **Plan approval and budgets** for teams that pay per use and need control
  - **Source rules per team,** for regulated or high-trust work (only official sources)
  - **Local language:** questions and reports in Urdu or Roman Urdu while searching English and local sources
  - **Self-hostable** for organisations that can't send their research topics to a consumer app

## Monetization

| Model | How it works | Good for |
|---|---|---|
| Monthly plan with a report quota | e.g. 30 / 100 / 300 reports a month, deeper reports count double | Individuals and small teams |
| Credits | Pay per report, price shown before start based on the plan's budget | Occasional users |
| Team seats + shared budget | Per-seat price plus a pooled research budget with admin caps | Companies |

A report costs a few dollars in API usage ([07-cost.md](07-cost.md)), so price per report must sit well above that. A cheap "quick" mode (fewer sub-questions, lower effort) and an expensive "deep" mode make the pricing easy to explain.

## Success metrics

| Metric | What it tells you |
|---|---|
| **Citation accuracy** | Share of cited statements that the quoted source really supports (human or LLM judge on samples). The headline quality number |
| **Evidence drop rate** | Share of submitted findings the evidence check rejects. Rising = the researcher prompt or model got worse |
| **Plan edit rate** | How often users change the plan. High = the planner misunderstands questions |
| **Report completion rate** | Jobs that end with a report, not "no evidence" or an error |
| **Time to report** | Minutes from approval to report |
| **Cost per report** | API cost, compared with what you charge |
| **Reports reopened / shared** | Whether people actually use the output |
