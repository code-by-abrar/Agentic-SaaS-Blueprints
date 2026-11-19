# Contributing

Thanks for helping! Contributions of every size are welcome: a typo fix, a clearer diagram, a bug fix in an MVP, or a whole new blueprint.

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems privately ([SECURITY.md](SECURITY.md)), never in a public issue.

## Ways to contribute

| You want to… | Do this |
|---|---|
| Fix a typo, broken link or unclear sentence | Open a pull request directly |
| Fix a bug in an MVP | Open an issue with steps to reproduce, or a pull request with a test that fails before your fix |
| Improve a blueprint's design | Open an issue first describing the change and why |
| Propose a new blueprint | Open a [blueprint request](../../issues/new?template=blueprint-request.yml) and wait for a maintainer's go-ahead before writing it |

## Running an MVP and its tests

```bash
cd blueprints/<name>/mvp
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest
```

Tests must pass **without an API key**. They use fake model responses (see `blueprints/customer-support/mvp/tests/fakes.py`).

## Writing a new blueprint

1. Copy `templates/blueprint-template/` to `blueprints/<short-name>/`.
2. Fill in every file. Delete the guidance comments as you go.
3. Build the MVP in `mvp/` following the rules below.
4. Go through the checklist at the end of this file.

### Writing style

- English, short sentences, active voice. Many readers are not native English speakers.
- Lead with the answer, then explain.
- Prefer tables and Mermaid diagrams over long paragraphs. Diagrams live inline in the Markdown (GitHub renders Mermaid).
- Every design choice says **why**, and when you would choose differently.
- Numbers (costs, limits, timings) state their assumptions.
- No real company, customer or personal data anywhere. Use fictional names and `example.com` emails.

### MVP rules

- **One core flow** that shows the blueprint's main idea, not the whole product.
- Runs with `docker compose up --build` and with a plain Python virtual environment.
- **Docker ports bound to `127.0.0.1`**, because MVPs have no login.
- Dependencies pinned to exact versions in `requirements.txt`; test-only tools in `requirements-dev.txt`.
- An `.env.example` with every setting and its default. Never commit `.env`.
- Offline tests with fake model responses; no network access in tests.
- Business rules (money, identity, safety) enforced in code and covered by unit tests, never left to the prompt alone.
- Uses the official Anthropic SDK; model configurable through an environment variable.

### Demo GIF (optional)

A demo GIF is welcome but not required. If you add one, record the real MVP running with a live API key, not a mock-up or a scripted animation. Keep it to 20–40 seconds and under 5 MB, save it as `assets/<blueprint-name>-demo.gif`, and embed it near the top of the MVP README.

## Blueprint checklist

Copy this into your pull request description:

- [ ] README starts with the **"Not production-ready" warning** linking `DISCLAIMER.md` and `SECURITY.md` (blueprint README **and** MVP README)
- [ ] Medical, legal, financial or farming topics: the warning also says it is not professional advice
- [ ] Quick Facts box complete, including "Last reviewed"
- [ ] All ten documents filled in; no template guidance left over
- [ ] Mermaid diagrams render on GitHub (check the pull request preview)
- [ ] Design decisions explain the tradeoffs
- [ ] Cost estimates state assumptions and the date of the prices used
- [ ] No real company data, personal data or secrets
- [ ] MVP runs with one command; tests pass offline
- [ ] Docker ports bound to `127.0.0.1`
- [ ] New MVP gaps (open endpoints, missing auth) added to the "Known limitations" table in `SECURITY.md`
- [ ] Links checked
- [ ] Blueprint added to the table in the root `README.md`
