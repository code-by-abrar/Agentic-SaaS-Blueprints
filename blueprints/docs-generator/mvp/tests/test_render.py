"""From Claude's JSON to Markdown: only IDs the repository backs; tables and signatures from code."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

from app.render import (
    AI_MARK, Links, build_zip, docs_home, evidence_labels, export_files, generated_paths, mkdocs_yml, module_pages,
    render_api, render_readme, resolve,
)
from app.mdtext import blocks
from app.writer import Targets
from tests.fakes import BAZAAR_TARGETS, NOTES_TARGETS, bazaar_docs, notes_docs

NOTES = Targets(**NOTES_TARGETS)


def resolved(facts, raw=None, targets=NOTES):
    return resolve(notes_docs() if raw is None else raw, facts, targets)


# ---------- resolve ----------


def test_a_good_reply_keeps_everything_and_drops_ids_from_the_prose(notes_api) -> None:
    docs, notes = resolved(notes_api[1])
    assert notes == []
    assert docs["overview"].startswith("notes-api lets you create, list, read and delete short notes over HTTP.\n\n")
    assert len(docs["features"]) == 4 and docs["configuration"]["E1"].startswith("The token")
    assert list(docs["structure"]) == ["D1", "F7", "F9", "F10", "D3"]


def test_unknown_ids_are_dropped_and_claims_without_evidence_are_left_out(notes_api) -> None:
    raw = notes_docs(
        features=[
            {"text": "Real feature", "evidence": ["r2", " S12 ", "X9", "E1"]},  # E is not evidence for a feature
            {"text": "Invented sync to the cloud", "evidence": ["F99"]},
        ],
        configuration=[{"ref": "E9", "description": "No such variable."}, {"ref": "E2", "description": "Path."}],
    )
    docs, notes = resolved(notes_api[1], raw)
    assert docs["features"] == [{"text": "Real feature", "evidence": ["R2", "S12"]}]
    assert docs["configuration"] == {"E2": "Path."}
    assert [n["code"] for n in notes] == ["no_evidence", "unknown_ids"]
    assert notes[0]["message"] == 'Left out a feature that points to nothing in the code: "Invented sync to the cloud"'
    assert notes[1]["message"] == "Claude referred to IDs that aren't in the repository (E1, E9, F99, X9); they were left out."


def test_an_authors_docstring_is_never_replaced(notes_api) -> None:
    raw = notes_docs(symbols=[{"ref": "S12", "summary": "AI words for a class that has a docstring."}],
                     routes=[{"ref": "R3", "summary": "AI words for a documented route."}])
    docs, notes = resolved(notes_api[1], raw)
    assert docs["symbols"] == {} and docs["routes"] == {}
    assert notes[-1]["message"].startswith("12 of the 13 items Claude was asked to describe got no description")


def test_the_symbol_limit_is_explained(notes_api) -> None:
    _, notes = resolved(notes_api[1], targets=Targets(**{**NOTES_TARGETS, "symbols_left_out": 4}))
    assert notes[-1]["code"] == "symbols_left_out" and "DOCS_MAX_SYMBOLS" in notes[-1]["message"]


def test_project_name_falls_back_to_the_manifest(bazaar) -> None:
    docs, _ = resolve(bazaar_docs(project_name="  "), bazaar[1], Targets(**BAZAAR_TARGETS))
    assert docs["project_name"] == "bazaar-rates"


def test_evidence_labels(notes_api) -> None:
    docs, _ = resolved(notes_api[1])
    labels = evidence_labels(docs, notes_api[1])
    assert labels["R2"] == "GET /notes" and labels["S12"] == "NoteStore" and labels["F2"] == "Dockerfile"


# ---------- the README ----------


def test_readme_sections_in_order(notes_api) -> None:
    docs, _ = resolved(notes_api[1])
    readme = render_readme(docs, notes_api[1], has_api_pages=True)
    prose = "\n".join(b.text for b in blocks(readme) if b.kind == "prose")
    headings = [line for line in prose.split("\n") if line.startswith("#")]
    assert headings == ["# notes-api", "## Features", "## Requirements", "## Installation", "## Running", "## Tests",
                        "## Configuration", "## API", "## Project structure", "## Documentation", "## License"]
    assert readme.endswith("MIT. See [LICENSE](LICENSE).\n")
    assert "```bash\n# Create a virtual environment\npython -m venv .venv\n\n# Activate it" in readme


def test_the_configuration_table_comes_from_code(notes_api) -> None:
    docs, _ = resolved(notes_api[1], notes_docs(configuration=[]))
    readme = render_readme(docs, notes_api[1], has_api_pages=False)
    assert "| `NOTES_API_TOKEN` | yes | - |  |" in readme  # complete even with no AI description
    assert "| `NOTES_DB_PATH` | no | `notes.db` |  |" in readme
    assert "`.env.example` lists them." in readme
    assert "## Documentation" not in readme


def test_computed_defaults_and_example_only_variables(bazaar) -> None:
    from dataclasses import replace

    facts = bazaar[1]
    facts = replace(facts, env=[*facts.env, replace(facts.env[0], id="E3", name="UNUSED", default=None, uses=[])])
    docs, _ = resolve(bazaar_docs(), facts, Targets(**BAZAAR_TARGETS))
    readme = render_readme(docs, facts, has_api_pages=True)
    assert "| `RATES_ADMIN_KEY` | no | set in the code | The key that adding" in readme
    assert "| `UNUSED` | unknown | - | (In the example file, but not read in the code.) |" in readme
    assert "## License" not in readme  # no license file: nothing invented


def test_route_table_uses_the_docstring_first(notes_api) -> None:
    docs, _ = resolved(notes_api[1])
    readme = render_readme(docs, notes_api[1], has_api_pages=True)
    assert "| `POST` | `/notes` | Create a note. Needs the X-API-Token header. |" in readme
    assert "| `GET` | `/notes` | Lists notes, newest first. |" in readme


def test_pipes_and_backticks_cant_break_the_markdown(notes_api) -> None:
    raw = notes_docs(configuration=[{"ref": "E2", "description": "a | b"}],
                     run=[{"command": "echo '```'", "note": "odd"}])
    docs, _ = resolved(notes_api[1], raw)
    readme = render_readme(docs, notes_api[1], has_api_pages=False)
    assert "| a \\| b |" in readme
    assert "````bash\n# odd\necho '```'\n````" in readme


# ---------- the API reference ----------


def test_api_pages_mark_ai_descriptions_and_link_the_code(notes_api) -> None:
    docs, _ = resolved(notes_api[1])
    pages = render_api(docs, notes_api[1], Links())
    assert list(pages) == ["docs/api/index.md", "docs/api/app-config-py.md", "docs/api/app-main-py.md",
                           "docs/api/app-routers-notes-py.md", "docs/api/app-store-py.md"]
    store = pages["docs/api/app-store-py.md"]
    assert store.startswith(f"# `app/store.py`\n\nKeeps notes in a SQLite file: add, get, list and delete. {AI_MARK}")
    assert "### `NoteStore`\n\n```python\nclass NoteStore(path: str)\n```\n\nKeeps notes in a SQLite file.\n" in store
    assert f"Adds a note and returns it with its new ID. {AI_MARK}" in store
    assert "Defined in [app/store.py, line 27](../../app/store.py#L27)." in store
    index = pages["docs/api/index.md"]
    assert "| [`app/main.py`](app-main-py.md) | The FastAPI application. |" in index
    assert f"| `GET` | `/health` | `health` in [`app/main.py`](app-main-py.md) | Says the API is running. {AI_MARK} |" in index


def test_route_handlers_are_documented_as_routes_only(notes_api) -> None:
    docs, _ = resolved(notes_api[1])
    page = render_api(docs, notes_api[1], Links())["docs/api/app-routers-notes-py.md"]
    assert "### `list_notes`" not in page and "### `require_token`" in page
    assert "| `GET` | `/notes/{note_id}` | [`get_note`](../../app/routers/notes.py#L39) |" in page


def test_github_links_and_missing_descriptions(bazaar) -> None:
    docs, _ = resolve(bazaar_docs(symbols=[]), bazaar[1], Targets(**BAZAAR_TARGETS))
    pages = render_api(docs, bazaar[1], Links(blob_base="https://github.com/o/r/blob/HEAD/"))
    rates = pages["docs/api/src-lib-rates-js.md"]
    assert "[Source code](https://github.com/o/r/blob/HEAD/src/lib/rates.js)" in rates
    assert "```javascript\ntoPerKg(price, unit)\n```\n\n*No description yet.*" in rates
    routes = pages["docs/api/src-routes-rates-js.md"]
    assert "[inline, line 8](https://github.com/o/r/blob/HEAD/src/routes/rates.js#L8)" in routes


def test_page_names_are_unique(notes_api) -> None:
    from dataclasses import replace

    facts = notes_api[1]
    extra = replace(facts.symbols[0], id="S99", file="app-store.py")
    pages = module_pages(replace(facts, symbols=[*facts.symbols, extra]))
    # Both paths make the name "app-store-py"; the first in sorted order keeps it.
    assert pages["app-store.py"] == "docs/api/app-store-py.md"
    assert pages["app/store.py"] == "docs/api/app-store-py-2.md"


def test_no_api_pages_without_symbols_or_routes(notes_api) -> None:
    from dataclasses import replace

    facts = replace(notes_api[1], symbols=[], routes=[])
    docs, _ = resolved(facts, notes_docs(symbols=[], routes=[], modules=[]), Targets())
    assert render_api(docs, facts, Links()) == {}
    assert generated_paths(facts) == {"README.md", "mkdocs.yml", "docs", "docs/index.md"}


# ---------- the export ----------


def test_docs_home_moves_links_but_not_code() -> None:
    readme = ("See [the API](docs/api/index.md), [`app/`](app/), [LICENSE](./LICENSE), [site](https://x.dev) and "
              "[top](#features). `[not](a link)`\n\n```bash\ncat [x](y)\n```\n")
    home = docs_home(readme)
    assert "[the API](api/index.md)" in home and "[`app/`](../app/)" in home and "[LICENSE](../LICENSE)" in home
    assert "[site](https://x.dev)" in home and "[top](#features)" in home
    assert "`[not](a link)`" in home and "cat [x](y)" in home


def test_mkdocs_yml_quotes_names(notes_api) -> None:
    text = mkdocs_yml('My "app": v2', notes_api[1])
    assert text.startswith('site_name: "My \\"app\\": v2"\ntheme:\n  name: readthedocs\nnav:\n  - Home: index.md\n')
    assert '      - "app/store.py": api/app-store-py.md\n' in text


def test_export_files_and_a_reproducible_zip(notes_api) -> None:
    docs, _ = resolved(notes_api[1])
    pages = render_api(docs, notes_api[1], Links())
    files = export_files("# notes-api\n", pages, notes_api[1], "notes-api")
    assert list(files)[:3] == ["README.md", "docs/api/app-config-py.md", "docs/api/app-main-py.md"]
    assert {"docs/index.md", "mkdocs.yml", "docs/api/index.md"} <= set(files)
    when = datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)
    data = build_zip(files, when)
    assert data == build_zip(files, when)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.namelist() == list(files)
        assert archive.read("README.md") == b"# notes-api\n"
        assert archive.getinfo("mkdocs.yml").date_time == (2026, 11, 20, 9, 30, 0)
