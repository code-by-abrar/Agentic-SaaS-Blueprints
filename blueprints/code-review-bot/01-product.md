# 1. Product

## Who uses it

| User | What they want | How the bot helps |
|---|---|---|
| **Pull request author** | Feedback before a teammate looks, so the human review is about design, not typos and missed `None` checks | A review within minutes of pushing, on the exact lines, with a suggested fix |
| **Reviewer / tech lead** | Spend review time on what matters | The obvious bugs are already pointed out; they review the bot's comments in seconds and go deeper elsewhere |
| **Engineering manager** | Faster merges without lowering the bar | Time to first review drops from hours to minutes; numbers on what the bot catches |
| **Org admin / security** | Control over which repositories are reviewed and where code goes | Per-repository on/off, rules, data retention, an audit log, self-hosting for strict teams |

## Core features

### For pull request authors

- Automatic review when a pull request is opened, updated, or marked ready for review.
- Comments on the changed lines, each with severity (`high`, `medium`, `low`), a category (bug, security, performance, error handling, maintainability, tests), an explanation and, when the fix is small, a one-click **suggestion**.
- A short summary of what the change does and its main risks.
- `/review` comment command to ask for a fresh review.
- React with 👎 on a comment to say it wasn't useful. The bot learns which kinds of comments a repository doesn't want.

### For reviewers

- The bot's verdict (`changes requested`, `commented`, `no issues found`) as a status check, never as an approval.
- Comments the bot left out are counted (not on a changed line, duplicates, over the limit), so nothing is silently hidden.

### For admins

- Turn the bot on per repository; choose the minimum severity and the maximum number of comments per pull request.
- Repository rules in a `REVIEW_GUIDELINES.md` file ("we use `Decimal` for money", "never log request bodies"). The bot reads it with every review.
- Paths to ignore (generated code, vendored libraries, fixtures).
- Choose the model and effort per repository, and see cost per pull request.

## User stories

| As a... | I want to... | So that... |
|---|---|---|
| author | get a review a few minutes after I push | I can fix the obvious problems before a human reads my code |
| author | see the fix as a suggestion I can apply with one click | small fixes take seconds |
| author | say a comment was wrong | the bot stops making the same mistake on my repository |
| reviewer | see only high-confidence comments | I don't learn to ignore the bot |
| reviewer | know the bot can't approve | branch protection still means a human looked at the change |
| security lead | be sure secrets in a diff are caught and not sent to a third party | a leaked key gets revoked, not spread further |
| admin | exclude `vendor/` and generated files | we don't pay for reviews nobody reads |
| manager | see how many bugs the bot caught before merge | I can tell whether it's worth the money |

## MVP vs full product

| Area | MVP (in [`mvp/`](mvp/)) | Full product |
|---|---|---|
| Input | Paste a diff in a web page, or pipe `git diff` into the CLI | GitHub App webhooks; GitLab and Bitbucket later |
| Context | The diff only | The diff plus the full changed files, related files and `REVIEW_GUIDELINES.md` |
| Review | One Claude call with structured output | Per-file calls for large pull requests, optional verifier pass, incremental re-review of new commits |
| Output | Comments shown on the diff; CLI exit code for CI | A GitHub review with line comments and suggestions, plus a status check |
| Secrets | Regex scan and redaction | The same, plus a dedicated scanner (for example gitleaks) |
| Feedback | None | 👎 reactions and resolved threads feed per-repository rules |
| Accounts | None | GitHub sign-in, organizations, roles, billing |
| Storage | SQLite | PostgreSQL, diffs deleted after a short retention period |

## Market and positioning

AI code review is a crowded and fast-moving space: the big code hosts ship their own AI review features and several startups sell dedicated review bots. Competing on "has AI review" doesn't work. Ways to stand out:

- **Quietness as a feature.** Publish your precision ("9 out of 10 comments are accepted") and the average number of comments per pull request. Most buyers have been burned by noisy bots.
- **Privacy and control.** A self-hosted version for teams that can't send code to a SaaS vendor, with the only outside call going to the model API and secrets redacted first.
- **Rules per repository.** Teams already have unwritten review rules. `REVIEW_GUIDELINES.md` makes them written and enforced.
- **Price for small teams and emerging markets.** Many tools price for US companies. A lower price per seat, local payment methods and invoices in local currency open a market that is often ignored.
- **Niche stacks.** Deep rules for one ecosystem (for example Django, Laravel or React Native) beat generic advice.

## Monetization

| Plan | Price idea | Includes |
|---|---|---|
| Free | $0 | Public repositories, community support |
| Team | $8–15 per active developer per month | Private repositories, guidelines file, feedback learning |
| Business | $20–30 per active developer per month | SSO, audit log, data retention controls, priority support |
| Self-hosted | Annual license | Runs in the customer's cloud with their own model API key |

"Active developer" means someone who opened a reviewed pull request that month, so teams don't pay for every account in the organization. Check the cost per pull request in [07-cost.md](07-cost.md) before you set prices: at the defaults, LLM cost per developer per month is a few dollars, so the Team plan has room for margin.

## Success metrics

| Metric | Why it matters | Target to aim for |
|---|---|---|
| **Comment acceptance rate** (comment resolved by a code change, or marked useful) | The best single measure of usefulness | > 60% |
| "Not useful" rate (👎 or dismissed) | Measures noise directly | < 15% |
| Comments per pull request | Too many and people stop reading | median ≤ 5 |
| Time from push to review | The main thing authors feel | < 5 minutes for a typical PR |
| Bugs caught before merge | What managers pay for; count accepted `high` comments | grows month over month |
| Cost per reviewed pull request | Protects margin | known per plan, alert on spikes |
