# 8. Roadmap

## Phases

| Phase | Time (small team) | Goal | Scope |
|---|---|---|---|
| **0. MVP** | 2–3 weeks | Prove the pipeline works | This repo's [`mvp/`](mvp/): plan approval, parallel researchers with web tools, evidence check, cited report, cost per report |
| **1. Pilot** | 5–7 weeks | One real team using it weekly | Job queue + workers, SSE progress, PostgreSQL, login, PDF text extraction (so PDF quotes are checked), exports (PDF, Docs), research eval set v1, per-job budgets |
| **2. SaaS** | 6–8 weeks | Many teams, self-serve | Teams with row-level security, monthly budgets, source rules per team, report library with search, share links, billing |
| **3. Depth** | 6–8 weeks | Better research, not just more | Follow-up questions that reuse evidence, a coverage check that launches one more researcher for a gap, a reviewer pass after the writer, custom search tools (academic, news archives, the team's own documents) |
| **4. Advanced** | ongoing | Grow | Scheduled monitoring ("what changed since last week"), Slack and browser extension, Urdu-first search over local sources, per-role model selection backed by evals |

## What to cut

When time is short, cut in this order (last = keep at all costs):

1. Exports beyond Markdown
2. Live streaming progress (polling is fine at first)
3. Report library search
4. Parallel researchers (run them one after another; slower, same quality)
5. ~~Plan approval~~, ~~evidence check~~, ~~budgets in code~~, ~~"no evidence, no report"~~: **never cut these.** They are what separate a research tool people can trust from a chatbot with links.

## Milestones and exit criteria

| Milestone | Done when |
|---|---|
| MVP | All tests pass; the "things to try" in the MVP README behave as described with a real key |
| Pilot start | Eval set ≥ 30 questions; citation accuracy ≥ 90% on a human-checked sample; security checklist done |
| Pilot success | A team uses it weekly for 4 weeks; fewer than 1 in 20 reports with a cited statement the source doesn't support; cost per report within budget |
| SaaS launch | Second team onboarded without engineering help; tenant-isolation tests pass; budgets enforced |

---

## Build it yourself

A 4-week plan for one person, for example as a final year project or a portfolio piece. Start from the MVP in this folder or from scratch.

### Week 1: One researcher
- FastAPI app with SQLite or PostgreSQL; tables `jobs`, `tasks`, `events`
- One researcher: Claude with `web_search` and `web_fetch`, answering a single question
- Handle `pause_turn` (resend unchanged), `refusal` and `max_tokens`
- Store the full conversation and print every search query and page read
- **Checkpoint:** you can ask one question and see exactly which pages the agent read

### Week 2: Evidence
- `submit_findings` tool with a strict schema: claim, URL, quote
- The evidence check as pure functions: URL fetched? quote on the page? with unit tests for spacing, curly quotes, ellipses, redirects and PDFs
- Store only checked findings; count the dropped ones by reason
- **Checkpoint:** a test where the model "invents" a quote, and your code drops it

### Week 3: Planner, parallel researchers, writer
- Planner with structured output; a plan screen where the user edits and approves sub-questions
- Run researchers in parallel with a thread pool (or a queue); one failure doesn't stop the others
- Writer that receives checked quotes as `search_result` blocks and returns citations; render `[n]` markers and a source list
- "No evidence, no report" rule
- Offline tests with scripted responses (see [`mvp/tests/fakes.py`](mvp/tests/fakes.py))
- **Checkpoint:** a full report where every number links to a real quote

### Week 4: Quality, cost and polish
- Budgets: sub-questions, searches, page reads, page size, resumes; cost per report on screen
- Eval set of 15–20 questions with a scoring script: citation accuracy (LLM judge), coverage, source quality ([09-risks-evals.md](09-risks-evals.md))
- Live progress (polling or SSE), report library, Markdown export
- Deploy on a VPS behind HTTPS with login ([06-deployment.md](06-deployment.md))
- **Checkpoint:** demo video, eval scores and average cost per report in your README

### Extensions (to make it a strong final year project)
1. **Urdu and Roman Urdu research:** questions and reports in Urdu, searching both English and Urdu sources; measure with its own eval set
2. **PDF evidence:** extract PDF text so quotes from reports and papers are checked too
3. **Follow-up questions** that reuse a report's evidence, and only research what's new
4. **Coverage check:** after research, a step that compares findings with the plan and launches one more researcher for the biggest gap
5. **Reviewer agent:** checks each cited sentence against its quote and flags unsupported ones before the user sees the report
6. **Your own search tool:** an academic paper search (for example an open scholarly API) as a custom tool next to the web tools
7. **Monitoring mode:** re-run a question weekly and write a "what changed" summary with citations

Each extension is a self-contained chapter for a project report: problem, design, implementation, evaluation.
