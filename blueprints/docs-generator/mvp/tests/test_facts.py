"""Facts found by code: symbols, routes with prefixes, env vars, scripts. The sample IDs are pinned here
because the scripted docs in fakes.py refer to them."""

from __future__ import annotations

from app.facts import RepoFacts, extract, join_route, normalize_package
from app.ingest import Snapshot


def facts_of(files: dict[str, str], skipped: list[dict[str, str]] | None = None) -> RepoFacts:
    return extract(Snapshot(files=dict(sorted(files.items())), skipped=skipped or []))


# ---------- the samples ----------


def test_notes_api_ids_and_files(notes_api) -> None:
    _, facts = notes_api
    ids = {f.id: f.path for f in facts.files}
    assert ids["F2"] == "Dockerfile" and ids["F7"] == "app/main.py" and ids["F9"] == "app/routers/notes.py"
    assert ids["F10"] == "app/store.py" and ids["F12"] == "tests/test_notes.py"
    assert [(d.id, d.path) for d in facts.dirs] == [("D1", "app"), ("D2", "app/routers"), ("D3", "tests")]
    roles = {f.path: f.role for f in facts.files}
    assert roles["app/main.py"] == "entry" and roles["tests/test_notes.py"] == "test"
    assert roles["LICENSE"] == "license" and roles[".env.example"] == "manifest"


def test_notes_api_routes_get_the_include_router_prefix(notes_api) -> None:
    _, facts = notes_api
    assert [(r.id, r.method, r.path, r.handler) for r in facts.routes] == [
        ("R1", "GET", "/health", "health"),
        ("R2", "GET", "/notes", "list_notes"),
        ("R3", "POST", "/notes", "create_note"),
        ("R4", "GET", "/notes/{note_id}", "get_note"),
        ("R5", "DELETE", "/notes/{note_id}", "delete_note"),
    ]
    assert facts.routes[2].doc == "Create a note. Needs the X-API-Token header."


def test_notes_api_symbols_signatures_and_docstrings(notes_api) -> None:
    _, facts = notes_api
    symbols = {s.id: s for s in facts.symbols}
    assert len(symbols) == 16
    assert symbols["S1"].signature == "class Settings(db_path: str, max_length: int, api_token: str)"
    assert symbols["S12"].name == "NoteStore" and symbols["S12"].doc == "Keeps notes in a SQLite file."
    assert symbols["S13"].signature == "NoteStore.add(title: str, body: str='') -> Note"
    assert symbols["S14"].doc == "The note with this ID, or None."
    assert not any(s.file.startswith("tests/") for s in facts.symbols)  # test files have no public API


def test_notes_api_env_vars_defaults_and_required(notes_api) -> None:
    _, facts = notes_api
    assert [(e.id, e.name, e.default, e.in_example) for e in facts.env] == [
        ("E1", "NOTES_API_TOKEN", None, True),  # os.environ["..."]: must be set
        ("E2", "NOTES_DB_PATH", "notes.db", True),
        ("E3", "NOTES_MAX_LENGTH", "2000", True),
    ]
    assert facts.env[0].uses == ["app/config.py:18"]


def test_notes_api_manifests(notes_api) -> None:
    _, facts = notes_api
    assert (facts.dockerfile, facts.ports, facts.license_name, facts.license_file) == ("Dockerfile", ["8000"], "MIT", "LICENSE")
    assert facts.dependencies == ["fastapi", "uvicorn"]
    assert facts.name == "" and facts.has_tests


def test_bazaar_routes_get_the_app_use_prefix(bazaar) -> None:
    _, facts = bazaar
    assert [(r.id, r.method, r.path, r.file) for r in facts.routes] == [
        ("R1", "GET", "/rates", "src/routes/rates.js"),
        ("R2", "GET", "/rates/:item", "src/routes/rates.js"),
        ("R3", "POST", "/rates", "src/routes/rates.js"),
        ("R4", "GET", "/health", "src/server.js"),
    ]
    assert all(r.handler == "" for r in facts.routes)  # inline arrow functions
    assert facts.routes[0].doc == "Today's rates for every item, cheapest first."


def test_bazaar_symbols_env_and_package_json(bazaar) -> None:
    _, facts = bazaar
    assert [(s.id, s.name) for s in facts.symbols] == [
        ("S1", "requireAdminKey"), ("S2", "normalizeItem"), ("S3", "toPerKg"), ("S4", "listRates"),
        ("S5", "findRate"), ("S6", "saveRate"),
    ]
    assert facts.symbols[1].doc == "Normalise an item name: lower case, trimmed, single spaces."  # @param dropped
    assert [(e.name, e.default) for e in facts.env] == [("PORT", "3000"), ("RATES_ADMIN_KEY", "(computed)")]
    assert facts.name == "bazaar-rates" and facts.node_engine == ">=20" and facts.package_manager == "npm"
    assert facts.npm_scripts == {"start": "node src/server.js", "dev": "node --watch src/server.js", "test": "node --test"}
    assert facts.dependencies == ["express"]


def test_ids_are_the_same_every_time(notes_api, settings) -> None:
    from tests.conftest import load_sample

    _, again = load_sample("notes-api", settings)
    assert again.to_dict() == notes_api[1].to_dict()


def test_facts_round_trip_through_a_dict(bazaar) -> None:
    facts = bazaar[1]
    assert RepoFacts.from_dict(facts.to_dict()) == facts


# ---------- Python ----------


def test_flask_blueprint_prefix_and_methods() -> None:
    facts = facts_of({
        "app.py": "from flask import Flask\nfrom views import bp\napp = Flask(__name__)\napp.register_blueprint(bp)\n",
        "views.py": (
            "from flask import Blueprint\nbp = Blueprint('items', __name__, url_prefix='/items')\n\n"
            "@bp.route('/<int:item_id>', methods=['GET', 'PUT'])\ndef item(item_id):\n    '''One item.'''\n"
        ),
    })
    assert [(r.method, r.path, r.doc) for r in facts.routes] == [("GET", "/items/<int:item_id>", "One item."),
                                                                 ("PUT", "/items/<int:item_id>", "One item.")]


def test_routes_inside_a_factory_and_include_router_of_a_local_router() -> None:
    facts = facts_of({
        "main.py": (
            "from fastapi import FastAPI, APIRouter\nrouter = APIRouter(prefix='/v1')\n\n"
            "@router.get('/ping')\ndef ping():\n    pass\n\n"
            "def create_app():\n    app = FastAPI()\n    app.include_router(router, prefix='/api')\n\n"
            "    @app.websocket('/ws')\n    async def ws(sock):\n        pass\n    return app\n"
        ),
    })
    assert [(r.method, r.path) for r in facts.routes] == [("GET", "/api/v1/ping"), ("WS", "/ws")]


def test_env_helpers_and_environ_get_are_found() -> None:
    facts = facts_of({
        "config.py": (
            "import os\n\ndef _env_int(name, default):\n    raw = os.getenv(name)\n    return int(raw) if raw else default\n\n"
            "PORT = _env_int('APP_PORT', 8080)\nDEBUG = os.environ.get('APP_DEBUG', 'false')\n"
            "URL = os.environ['DATABASE_URL']\nNAME = os.getenv('APP_NAME', default=f'x{1}')\n"
        ),
        ".env.sample": "export DATABASE_URL=postgres://\nUNUSED_VAR=1\n",
    })
    assert [(e.name, e.default, e.in_example, bool(e.uses)) for e in facts.env] == [
        ("APP_DEBUG", "false", False, True),
        ("APP_NAME", "(computed)", False, True),
        ("APP_PORT", "8080", False, True),
        ("DATABASE_URL", None, True, True),
        ("UNUSED_VAR", None, True, False),
    ]


def test_private_names_and_all_decide_what_is_public() -> None:
    facts = facts_of({
        "lib.py": "__all__ = ['shown']\n\ndef shown():\n    pass\n\ndef hidden():\n    pass\n\ndef _private():\n    pass\n",
        "other.py": "class Thing:\n    def run(self, x: int) -> int:\n        return x\n    def _inner(self):\n        pass\n",
    })
    assert [s.name for s in facts.symbols] == ["shown", "Thing", "Thing.run"]
    assert facts.symbols[2].signature == "Thing.run(x: int) -> int"


def test_a_file_that_isnt_python_3_is_noted_not_fatal() -> None:
    facts = facts_of({"old.py": "print 'hello'\n", "ok.py": "def f():\n    pass\n"})
    assert facts.notes == ["old.py: could not parse as Python 3, read as text only"]
    assert [s.name for s in facts.symbols] == ["f"]


def test_pyproject_requirements_and_python_version() -> None:
    facts = facts_of({
        "pyproject.toml": (
            '[project]\nname = "tool-x"\nrequires-python = ">=3.10"\ndependencies = [\n  "httpx>=0.27",\n'
            '  "Rich[jupyter]",\n]\n\n[project.optional-dependencies]\ndev = ["pytest"]\n\n'
            '[project.scripts]\ntool-x = "tool_x.cli:main"\n'
        ),
        "requirements-dev.txt": "-r requirements.txt\nruff==0.9  # lint\n# comment\n",
    })
    assert facts.name == "tool-x" and facts.python_requires == ">=3.10"
    assert facts.py_scripts == {"tool-x": "tool_x.cli:main"}
    assert facts.dependencies == ["httpx", "pytest", "rich", "ruff"]


def test_poetry_dependencies() -> None:
    facts = facts_of({"pyproject.toml": '[tool.poetry]\nname = "p"\n\n[tool.poetry.dependencies]\npython = "^3.11"\n'
                                        'Flask_Login = "^0.6"\n'})
    assert facts.name == "p" and facts.dependencies == ["flask-login"]


# ---------- JavaScript and other manifests ----------


def test_esm_exports_jsdoc_and_routes_mounted_with_import() -> None:
    facts = facts_of({
        "server.mjs": "import express from 'express';\nimport users from './users.mjs';\nconst app = express();\n"
                      "app.use('/users', users);\n",
        "users.mjs": (
            "import { Router } from 'express';\nconst router = Router();\n\n/** List users. */\n"
            "router.get('/', listUsers);\n\nexport async function listUsers(req, res) {}\n"
            "export const count = (a, b) => a + b;\nfunction internal() {}\nexport default router;\n"
        ),
        "client.js": "axios.get('/not/a/route');\nmap.get('key');\n",
    })
    assert [(r.method, r.path, r.handler, r.doc) for r in facts.routes] == [("GET", "/users", "listUsers", "List users.")]
    assert [(s.name, s.signature) for s in facts.symbols] == [("listUsers", "async listUsers(req, res)"),
                                                              ("count", "count(a, b)")]


def test_yarn_bins_makefile_compose_and_python_version_file() -> None:
    facts = facts_of(
        {
            "package.json": '{"name": "@acme/cli", "bin": "bin/cli.js", "scripts": {"build": "tsc"}}',
            "Makefile": "VAR := 1\n.PHONY: test\ntest:\n\tpytest\nbuild: deps\n\techo\n",
            "compose.yaml": "services: {}\n",
            ".python-version": "3.12.4\n",
        },
        skipped=[{"path": "yarn.lock", "reason": "lockfile"}],
    )
    assert facts.package_manager == "yarn" and facts.bins == ["cli"]
    assert facts.make_targets == ["build", "test"]
    assert facts.compose_file == "compose.yaml" and facts.python_requires == "3.12.4"


def test_licenses_are_named() -> None:
    assert facts_of({"LICENSE": "Apache License\nVersion 2.0, January 2004"}).license_name == "Apache-2.0"
    assert facts_of({"COPYING": "GNU GENERAL PUBLIC LICENSE Version 3"}).license_name == "GPL-3.0"
    assert facts_of({"LICENSE.md": "All rights reserved."}).license_name == "Custom (see the license file)"


def test_urls_and_names_are_collected() -> None:
    facts = facts_of({"README.md": "See https://example.org/docs. And (https://x.dev/a)\n", "a.py": "def handle_it(): pass\n"})
    assert facts.urls == ["https://example.org/docs", "https://x.dev/a"]
    assert "handle_it" in facts.names and "See" in facts.names


def test_join_route_and_normalize_package() -> None:
    assert join_route("/notes", "", "/{id}") == "/notes/{id}"
    assert join_route("", "") == "/"
    assert join_route("/api/", "/v1/", "x") == "/api/v1/x"
    assert normalize_package("Flask_Login.ext") == "flask-login-ext"
