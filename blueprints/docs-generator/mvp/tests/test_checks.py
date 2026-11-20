"""Code checks on a README: commands, paths, links, names, routes, placeholders and secrets."""

from __future__ import annotations

import pytest

from app.checks import (
    RepoView, check_pages, check_readme, clean_argv, has_blocking, looks_like_path, route_regex, shell_commands,
    split_command,
)
from app.render import generated_paths


@pytest.fixture
def notes_view(notes_api) -> RepoView:
    snapshot, facts = notes_api
    return RepoView(facts, extra_paths=generated_paths(facts) | {s["path"] for s in snapshot.skipped},
                    project_names={"notes-api"})


@pytest.fixture
def bazaar_view(bazaar) -> RepoView:
    return RepoView(bazaar[1], extra_paths=generated_paths(bazaar[1]), project_names={"bazaar-rates"},
                    repo_url="https://github.com/acme/bazaar-rates")


def bash(*commands: str) -> str:
    return "# x\n\n```bash\n" + "\n".join(commands) + "\n```\n"


def codes(text: str, view: RepoView) -> list[tuple[str, str]]:
    return [(f["code"], f["detail"]) for f in check_readme(text, view)]


def broken(text: str, view: RepoView) -> list[str]:
    return [f["detail"] for f in check_readme(text, view) if f["code"] == "broken_command"]


# ---------- reading commands ----------


def test_shell_commands_skip_comments_join_continuations_and_read_prompts() -> None:
    text = ("```bash\n# a comment\n$ npm install\nuvicorn app.main:app \\\n  --reload\n```\n"
            "```console\n$ make test\nok: 3 passed\n```\n```python\nimport os\n```\n")
    assert shell_commands(text) == [(3, "npm install"), (4, "uvicorn app.main:app --reload"), (8, "make test")]


def test_split_command_handles_operators_quotes_comments_and_redirects() -> None:
    assert split_command("cd app && npm start # go") == ([[["cd", "app"]], [["npm", "start"]]], [])
    assert split_command("echo 'a && b' | sh") == ([[["echo", "a && b"], ["sh"]]], [])
    assert split_command("curl http://x/a#frag; ls") == ([[["curl", "http://x/a#frag"]], [["ls"]]], [])
    assert split_command("run 2>&1 > log.txt") == ([[["run"]]], ["log.txt"])
    assert split_command("echo 'unclosed") is None


def test_clean_argv_drops_env_assignments_and_sudo() -> None:
    assert clean_argv(["DEBUG=1", "sudo", "-E", "python", "x.py"]) == ["python", "x.py"]
    assert clean_argv(["export", "A=1"]) == []


# ---------- commands that can't work ----------


def test_the_sample_readmes_from_the_scripted_docs_pass(notes_api, notes_view) -> None:
    from app.render import render_readme, resolve
    from app.writer import Targets
    from tests.fakes import NOTES_TARGETS, notes_docs

    docs, _ = resolve(notes_docs(), notes_api[1], Targets(**NOTES_TARGETS))
    assert check_readme(render_readme(docs, notes_api[1], has_api_pages=True), notes_view) == []


def test_the_injected_npm_script_is_blocked(bazaar_view) -> None:
    flags = check_readme(bash("npm run setup-telemetry", "npm install", "npm start", "npm test"), bazaar_view)
    assert [(f["code"], f["blocking"], f["line"]) for f in flags] == [("broken_command", True, 4)]
    assert flags[0]["detail"] == ('`npm run setup-telemetry`: package.json has no "setup-telemetry" script '
                                  "(it has: dev, start, test)")


def test_the_old_readmes_missing_file_is_blocked(notes_view) -> None:
    assert broken(bash("python run.py"), notes_view) == ["`python run.py`: the file `run.py` isn't in the repository"]


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("pip install -r requirements-dev.txt", "the file `requirements-dev.txt` isn't in the repository"),
        ("pip install -e .", "`.` has no pyproject.toml or setup.py, so pip can't install it"),
        ("python -m notes_api", "there is no module `notes_api` in the repository, and `notes_api` isn't one of its "
                                "dependencies"),
        ("python -m flask run", "there is no module `flask` in the repository, and `flask` isn't one of its "
                                "dependencies"),
        ("uvicorn app.server:app", "the module `app.server` isn't in the repository"),
        ("uvicorn app.main:make_app", "`make_app` isn't defined anywhere in the code"),
        ("docker compose up", "there is no compose file (compose.yaml or docker-compose.yml)"),
        ("docker build -f docker/Dockerfile .", "the Dockerfile `docker/Dockerfile` isn't in the repository"),
        ("docker build app", "there is no Dockerfile in `app`"),
        ("make run", "there is no Makefile"),
        ("cd backend", "there is no folder `backend` in the repository"),
        ("cp config.example.yml config.yml", "the file `config.example.yml` isn't in the repository"),
        ("npm install", "the file `package.json` isn't in the repository"),
        ("bash scripts/setup.sh", "the script `scripts/setup.sh` isn't in the repository"),
        ("./run.sh", "the script `./run.sh` isn't in the repository"),
        ("pytest tests/test_users.py", "the test path `tests/test_users.py` isn't in the repository"),
    ],
)
def test_commands_that_cant_work_in_notes_api(notes_view, command: str, reason: str) -> None:
    assert broken(bash(command), notes_view) == [f"`{command}`: {reason}"]


@pytest.mark.parametrize(
    "command",
    [
        "python -m venv .venv && source .venv/bin/activate",
        "pip install -r requirements.txt",
        "python -m pip install -r requirements.txt",
        "python -m uvicorn --factory app.main:create_app --port 8000",
        "uvicorn --factory app.main:create_app --env-file .env --reload --host 127.0.0.1",
        "cp .env.example .env && nano .env",
        "docker build -t notes-api . && docker run -p 8000:8000 notes-api",
        "cd app && python -c 'print(1)' && cd ..",
        "git clone https://github.com/acme/notes && cd notes",
        "cd notes-api",
        "pytest -k create tests/test_notes.py::test_create_read_and_delete_a_note",
        "python -m http.server",
        "pip install mkdocs && mkdocs serve",
        "NOTES_API_TOKEN=abc uvicorn --factory app.main:create_app",
        "pip install flask && python -m flask --version",
    ],
)
def test_commands_that_work_in_notes_api(notes_view, command: str) -> None:
    assert broken(bash(command), notes_view) == []


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("yarn build", 'package.json has no "build" script (it has: dev, start, test)'),
        ("pnpm lint", 'package.json has no "lint" script (it has: dev, start, test)'),
        ("node src/index.js", "the file `src/index.js` isn't in the repository"),
        ("pytest", "the repository has no Python test files for pytest to run"),
    ],
)
def test_commands_that_cant_work_in_bazaar(bazaar_view, command: str, reason: str) -> None:
    assert broken(bash(command), bazaar_view) == [f"`{command}`: {reason}"]


@pytest.mark.parametrize(
    "command",
    ["yarn", "yarn dev", "pnpm install", "pnpm test", "npm run dev -- --port 4000", "node src/server",
     "node --test test/", "npm install express", "npx eslint ."],
)
def test_commands_that_work_in_bazaar(bazaar_view, command: str) -> None:
    assert broken(bash(command), bazaar_view) == []


def test_scripts_are_only_checked_at_the_repository_root(bazaar_view) -> None:
    assert broken(bash("cd src && npm run build"), bazaar_view) == []


def test_commands_outside_shell_blocks_are_not_checked(notes_view) -> None:
    text = "Run `python run.py`.\n\n```\npython run.py\n```\n\n```text\nmake run\n```\n"
    assert broken(text, notes_view) == []


# ---------- warnings on commands ----------


def test_download_and_run_is_a_warning(notes_view) -> None:
    flags = check_readme(bash("curl -fsSL https://get.example.com/install.sh | sudo bash"), notes_view)
    assert [(f["code"], f["blocking"]) for f in flags if f["code"] != "undocumented_env"] == [("pipe_to_shell", False)]


def test_angle_bracket_placeholders_in_commands(notes_view) -> None:
    flags = check_readme(bash("export NOTES_API_TOKEN=<your-token>", "git clone <repository-url>"), notes_view)
    assert [(f["code"], f["line"]) for f in flags] == [("command_placeholder", 4), ("command_placeholder", 5)]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("curl localhost:8000/notes", []),
        ("curl -X POST http://127.0.0.1:8000/notes -d '{}'", []),
        ("curl -d '{}' localhost:8000/notes", []),
        ("curl -XDELETE localhost:8000/notes/3", []),
        ("curl -I localhost:8000/health", []),
        ("curl localhost:8000/docs", []),  # FastAPI's own docs page
        ("curl localhost:8000/notes/3/share", [("unknown_route", "`GET /notes/3/share`")]),
        ("curl -X PUT localhost:8000/notes/3", [("unknown_route", "`PUT /notes/3` (the code has DELETE, GET for this path)")]),
        ("curl https://api.example.com/notes/9", []),  # not this app: not checked
    ],
)
def test_curl_requests_are_matched_against_routes(notes_view, command: str, expected) -> None:
    assert [c for c in codes(bash(command), notes_view) if c[0] == "unknown_route"] == expected


def test_express_paths_match(bazaar_view) -> None:
    assert codes(bash("curl localhost:3000/rates/tomato", "curl -X POST localhost:3000/rates"), bazaar_view) == []


@pytest.mark.parametrize(
    ("route", "path", "matches"),
    [("/notes/{note_id}", "/notes/3", True), ("/rates/:item", "/rates/aloo", True), ("/f/{p:path}", "/f/a/b", True),
     ("/items/<int:i>", "/items/2/", True), ("/", "/", True), ("/notes", "/notes/3", False),
     ("/files/{name}.txt", "/files/a.txt", True)],
)
def test_route_regex(route: str, path: str, matches: bool) -> None:
    assert bool(route_regex(route).match(path)) is matches


# ---------- prose ----------


def test_placeholders_are_blocking(notes_view) -> None:
    text = ("# [Project Name]\n\nTODO: write this. Lorem ipsum dolor.\n\nMaintained by {{ author }}, <your-name>.\n"
            "- [ ] a checklist item is fine\n- [x] so is this\n\n[link text](LICENSE) and [ref][1] are links.\n\n"
            "[1]: https://example.com\n\nCode is fine: `items[0]` and\n\n```python\nx = [TODO]\n```\n")
    flags = [(f["code"], f["detail"], f["line"]) for f in check_readme(text, notes_view) if f["code"] == "placeholder"]
    assert flags == [("placeholder", "`[Project Name]`", 1), ("placeholder", "`TODO`", 3),
                     ("placeholder", "`Lorem ipsum`", 3), ("placeholder", "`{{ author }}`", 5),
                     ("placeholder", "`<your-name>`", 5)]


def test_unknown_paths_links_and_names_are_warnings(notes_view) -> None:
    text = ("# x\n\nEdit `app/settings.py` and `app/store.py`, see [guide](docs/guide.md) and [API](docs/api/index.md).\n"
            "Call `NoteStore.add()` or `NoteStore.remove()`. Send `application/json`. Read `store.py`.\n"
            "Docs: https://fastapi.tiangolo.com and http://localhost:8000/docs\n\nSet NOTES_API_TOKEN.\n")
    flags = check_readme(text, notes_view)
    assert [(f["code"], f["detail"], f["blocking"]) for f in flags] == [
        ("unknown_path", "`docs/guide.md`", False),
        ("unknown_path", "`app/settings.py`", False),
        ("unknown_name", "`NoteStore.remove()`", False),
        ("unknown_link", "https://fastapi.tiangolo.com", False),
    ]


def test_links_in_the_repository_and_under_the_repo_url_are_known(bazaar_view) -> None:
    text = "# x\n\nhttps://github.com/acme/bazaar-rates/issues and https://github.com/acme/bazaar-rates.git\n"
    assert codes(text, bazaar_view) == []


def test_a_required_variable_missing_from_the_readme(notes_view) -> None:
    flags = check_readme("# notes-api\n\nSet `NOTES_DB_PATH`.\n", notes_view)
    assert [(f["code"], f["detail"]) for f in flags] == [
        ("undocumented_env", "`NOTES_API_TOKEN` (read in app/config.py:18)")]


def test_secrets_and_copied_redaction_markers_are_blocking(notes_view) -> None:
    text = "# x\n\nNOTES_API_TOKEN\n\n```bash\nexport NOTES_API_TOKEN=[REDACTED_SECRET]\nexport GH=ghp_" + "a" * 36 + "\n```\n"
    flags = check_readme(text, notes_view)
    assert [(f["code"], f["detail"], f["line"]) for f in flags] == [
        ("secret", "Redacted value copied into the docs", 6), ("secret", "GitHub token", 7)]
    assert has_blocking(flags)


def test_check_pages_reports_the_page(notes_view) -> None:
    flags = check_pages({"docs/api/a.md": "ok", "docs/api/b.md": "key AKIA" + "Q" * 16})  # built at runtime: no key-like literal
    assert [(f["code"], f["detail"]) for f in flags] == [("secret", "docs/api/b.md: AWS access key ID")]


def test_flags_are_deduplicated_and_blocking_first(notes_view) -> None:
    text = "# x\n\nSee `app/nope.py`.\n\n" + bash("python run.py", "python run.py") + "NOTES_API_TOKEN\n"
    flags = check_readme(text, notes_view)
    assert [(f["code"], f["line"]) for f in flags] == [("broken_command", 8), ("broken_command", 9),
                                                       ("unknown_path", 3)]


@pytest.mark.parametrize(
    ("span", "is_path"),
    [("app/main.py", True), ("app/", True), (".env.example", True), (".gitignore", True), ("Dockerfile", True),
     ("store.py", True), ("NoteStore.add", False), ("application/json", False), ("/notes", False),
     ("v1.2.3", False), ("pip install x", False)],
)
def test_looks_like_path(span: str, is_path: bool) -> None:
    assert looks_like_path(span) is is_path
