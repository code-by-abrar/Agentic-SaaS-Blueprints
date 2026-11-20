# 1. Product

## Who uses it

| User | Situation | What they need |
|---|---|---|
| Student or junior developer | A final year project or portfolio repo with a one-line README, due for a viva or a job application | A README a reviewer can follow: what it does, how to run it, how it is organised |
| Open-source maintainer | The code grew, the README didn't. Issues ask "how do I run this?" | Docs that match the code today, and a warning when they stop matching |
| Freelancer or small agency | Handing a project over to a client or another developer | Setup steps that actually work, every setting explained, an API reference |
| Team lead | An internal service nobody has documented since its author left | A first draft from the code that the team corrects, instead of a blank page |

All of them know their code better than any tool. What they don't have is the time to write docs, and the patience to check every command in them.

## Core features

### For the developer

| Feature | How it works |
|---|---|
| Three ways in | Upload a zip, paste a public GitHub link, or (full product) install a GitHub App for private repositories |
| A README for an audience | "Users" (install, run, use) or "contributors" (also the code layout and how to run the tests) |
| An API reference | One page per module: every public function, class and HTTP route with its real signature, a link to the line, and a description |
| Facts from code, prose from the model | Code finds the routes, environment variables (with defaults and which are required), scripts, Makefile targets, Docker files and license. The model writes the words and points to those facts by ID; code renders the tables |
| The author's words first | A docstring the author wrote is used as it is. The model only describes what has none, and those descriptions are marked "AI-written" |
| Checked against the repository | Every command in the README is checked: npm scripts, files, Python modules, `pip -r` files, Makefile targets, compose files, folders. Plus links, paths, names and `curl` examples against the real routes |
| You edit, it checks again | The README is a draft. Every save is checked again, and the export stays locked while a blocking problem remains (a secret, a placeholder, a command that can't work) |
| Questions instead of guesses | What the repository doesn't say (how to get an API key, which database version) comes back as questions for the developer, not as invented text |
| Secrets stay out | `.env` files and keys are never read; known secret formats in other files are replaced before anything is sent to the Claude API |
| Export | A zip with `README.md`, `docs/` (the API reference) and `mkdocs.yml`, ready for a docs site |

### For teams (full product)

| Feature | How it works |
|---|---|
| GitHub App with least privilege | Read-only access to contents; pull request access only if the team turns on PR mode |
| Docs as a pull request | The export becomes a branch and a pull request for a human to review. The app never pushes to the default branch |
| Drift check on every push | The checks are code, so they run on every push for free: "the README says `npm run build`, but `package.json` no longer has a build script" fails the check |
| Incremental updates | Tables (routes, settings, signatures) are re-rendered by code when the code changes; the model is only asked about new undocumented functions. A push rarely needs a full run |
| Docs site preview | `mkdocs build` in a sandbox, published to a preview URL |

## User stories

- As a student, I upload my project zip the night before my viva and get a README I can read through, fix in a few places and submit.
- As a maintainer, I see that the generated README's `npm run setup-telemetry` is flagged as "package.json has no such script", and I learn that my old README had a hidden instruction in an HTML comment.
- As a developer, I answer the "questions for you" (how to get the API key) in the notes and regenerate, instead of editing the same paragraph by hand.
- As a team lead, I get a pull request with updated docs after a refactor, and a red check when someone renames a script without updating the README.
- As a reviewer of AI output, I can tell which function descriptions the author wrote and which the AI wrote.

## MVP vs full product

| Capability | MVP | Full product |
|---|---|---|
| Sources | Zip upload, public GitHub link, two bundled samples | Plus a GitHub App for private repositories, GitLab later |
| Languages with symbols and routes | Python (`ast`), JavaScript and TypeScript (regular expressions) | Plus Go, Java, Ruby, PHP, C# with tree-sitter |
| Output | README, API reference pages, `mkdocs.yml`, as a zip | Plus a pull request, a hosted docs preview, a changelog entry |
| Checks | On the README after generation and on every edit | Plus on every push (drift check), as a GitHub check |
| Updates | Regenerate by hand | Incremental: code re-renders tables, the model describes only what is new |
| Users | One local user, no login | Accounts, teams, plans, usage limits |

## Out of scope, by design

| Not built | Why |
|---|---|
| Running the repository's code, tests or install scripts to "verify" the docs | The repository is untrusted. `npm install` and `pip install` run arbitrary code. Commands are checked by looking them up, never by running them |
| Pushing to the default branch | Docs change what newcomers do first. A person reviews and merges every change |
| Writing code comments or docstrings into the source | The tool documents code; it doesn't change it. Docstring suggestions in a PR are a possible later feature, reviewed like any code change |
| Inventing "how to get an API key" or "deploy to production" steps | Those facts aren't in the code. They become questions for the developer |
| Badges, logos, screenshots, sponsorship lines | Decoration the repository doesn't support is where hidden instructions and invented claims slip in |
| Reading `.env`, keys or credential files, even if uploaded | They are never needed for docs, and must never reach a third party |

## Market and positioning

Developers already ask a general chatbot to "write a README for this repo". That gives fluent text with commands that don't exist, features the code doesn't have, and no way to know which is which. Documentation tools for API specs (OpenAPI generators) are exact but cover only the API, and only when there is a spec.

This product sits between them: **the model writes, the code checks**. Its promise is not "great prose" but "nothing in these docs contradicts your code, and you can see where every claim comes from". The drift check turns that into an ongoing reason to keep it installed.

For the people this repository is written for, the most common case is a student or junior developer with a good project and a bad README. A clear README with commands that work is a real advantage in a viva or a job application.

## Monetization

| Plan | Price (example) | Includes |
|---|---|---|
| Free | $0 | Public repositories and zip uploads, 3 runs a month on Sonnet 5.5 |
| Pro | $8 per developer per month | Private repositories through the GitHub App, 30 runs a month, PR mode, drift check on every push |
| Team | $6 per seat per month, 3 seats minimum | Shared projects, required review before export, usage reports |

The cost of one run is in [07-cost.md](07-cost.md): about $0.33 for a typical repository on Opus 5.5. The plan prices only work because a push doesn't trigger a full run: checks are free and updates are incremental.

## Success metrics

| Metric | Target | Why |
|---|---|---|
| Exported READMEs with zero blocking flags at export | 100% (enforced) | The export is locked otherwise |
| Commands flagged per generated README, before edits | Falling over time | Measures how often the model writes commands the repository can't run |
| Edit distance between the AI README and the exported README | Small, and falling | The best signal of draft quality from real use |
| AI-written descriptions changed by the developer | Under 20% | Measures description accuracy |
| Drift checks that catch a real break | Tracked per team | The reason teams keep the app installed |
| LLM cost per active user per month | Under 40% of the plan price | See [07-cost.md](07-cost.md) |
