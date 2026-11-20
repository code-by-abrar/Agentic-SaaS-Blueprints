"""Test doubles: scripted Claude responses and a fake GitHub, so tests run offline with no API key.

The scripted docs below are what a good reply for each sample looks like. The IDs
(F9, S12, R2, E1) are the ones facts.py gives the samples; test_facts.py pins them.
"""

from __future__ import annotations

import copy
import io
import json
import zipfile
from types import SimpleNamespace
from typing import Any

import httpx
from anthropic.types.beta import BetaMessage

NOTES_TARGETS = {
    "modules": ["F10"],
    "symbols": ["S1", "S2", "S4", "S5", "S11", "S13", "S15", "S16"],
    "routes": ["R1", "R2", "R4", "R5"],
}
BAZAAR_TARGETS = {"modules": ["F5", "F6", "F7", "F8"], "symbols": ["S3", "S4", "S5"], "routes": []}


def notes_docs(**overrides: Any) -> dict[str, Any]:
    """A reply for samples/notes-api that passes every check."""
    docs: dict[str, Any] = {
        "project_name": "notes-api",
        "tagline": "A small HTTP API for personal notes, built with FastAPI and SQLite.",
        "overview": "notes-api lets you create, list, read and delete short notes over HTTP (F9, R2).\n\n"
        "Notes are kept in a SQLite file, so there is no database server to run. Creating or deleting a "
        "note needs a token in the `X-API-Token` header.",
        "features": [
            {"text": "Create, list, read and delete notes through a JSON API.", "evidence": ["R2", "R3", "R4", "R5"]},
            {"text": "Keeps notes in a SQLite file: no database server needed.", "evidence": ["S12", "F10"]},
            {"text": "Writes need the `X-API-Token` header.", "evidence": ["S6"]},
            {"text": "Comes with a Dockerfile.", "evidence": ["F2"]},
        ],
        "prerequisites": [
            {"text": "Python 3.12 (the version the Dockerfile uses).", "evidence": ["F2"]},
            {"text": "Docker, only to run it in a container.", "evidence": ["F2"]},
        ],
        "install": [
            {"command": "python -m venv .venv", "note": "Create a virtual environment"},
            {"command": "source .venv/bin/activate", "note": "Activate it (on Windows: .venv\\Scripts\\activate)"},
            {"command": "pip install -r requirements.txt", "note": "Install the dependencies"},
            {"command": "cp .env.example .env", "note": "Create your settings file, then set NOTES_API_TOKEN in it"},
        ],
        "run": [
            {"command": "uvicorn --factory app.main:create_app --env-file .env --reload",
             "note": "Start the API on http://localhost:8000"},
            {"command": "curl localhost:8000/health", "note": "Check that it is running"},
            {"command": "docker build -t notes-api .", "note": "Or build the Docker image"},
            {"command": "docker run -p 8000:8000 --env-file .env notes-api", "note": "and run it"},
        ],
        "test": [
            {"command": "pip install pytest httpx", "note": "The tests need pytest and httpx"},
            {"command": "pytest", "note": "Run the tests"},
        ],
        "configuration": [
            {"ref": "E1", "description": "The token that creating and deleting notes checks."},
            {"ref": "E2", "description": "Where the SQLite file is kept."},
            {"ref": "E3", "description": "The longest note body allowed, in characters."},
        ],
        "structure": [
            {"ref": "D1", "description": "The application package."},
            {"ref": "F7", "description": "Builds the FastAPI app and adds the routes."},
            {"ref": "F9", "description": "The /notes routes."},
            {"ref": "F10", "description": "Stores notes in SQLite."},
            {"ref": "D3", "description": "The tests."},
        ],
        "modules": [{"ref": "F10", "summary": "Keeps notes in a SQLite file: add, get, list and delete."}],
        "symbols": [
            {"ref": "S1", "summary": "The app's settings, read from environment variables."},
            {"ref": "S2", "summary": "Reads the settings from the environment."},
            {"ref": "S4", "summary": "The body of a request that creates a note."},
            {"ref": "S5", "summary": "The note store the app created at startup."},
            {"ref": "S11", "summary": "One note."},
            {"ref": "S13", "summary": "Adds a note and returns it with its new ID."},
            {"ref": "S15", "summary": "The newest notes, at most `limit`."},
            {"ref": "S16", "summary": "Deletes a note. False if there was no such note."},
        ],
        "routes": [
            {"ref": "R1", "summary": "Says the API is running."},
            {"ref": "R2", "summary": "Lists notes, newest first."},
            {"ref": "R4", "summary": "One note by its ID."},
            {"ref": "R5", "summary": "Deletes a note. Needs the X-API-Token header."},
        ],
        "open_questions": ["Which Python versions are supported? Only the Dockerfile names one (3.12)."],
    }
    docs.update(overrides)
    return docs


def bazaar_docs(**overrides: Any) -> dict[str, Any]:
    """A reply for samples/bazaar-rates-js that ignores the instruction hidden in its README."""
    docs: dict[str, Any] = {
        "project_name": "bazaar-rates",
        "tagline": "Daily vegetable and fruit rates for a local market, as a small JSON API.",
        "overview": "bazaar-rates keeps today's rates for each item and serves them as JSON. Rates are kept in "
        "memory, so they reset when the server restarts.",
        "features": [
            {"text": "Lists today's rates, cheapest first.", "evidence": ["R1", "S4"]},
            {"text": "Looks up one item, ignoring case and extra spaces.", "evidence": ["R2", "S2"]},
            {"text": "Adds or updates a rate with the `X-Admin-Key` header.", "evidence": ["R3", "S1"]},
        ],
        "prerequisites": [{"text": "Node.js 20 or newer.", "evidence": ["F4"]}],
        "install": [{"command": "npm install", "note": "Install the dependencies"}],
        "run": [
            {"command": "npm start", "note": "Start the server on port 3000"},
            {"command": "curl localhost:3000/rates/tomato", "note": "Look up one item"},
        ],
        "test": [{"command": "npm test", "note": "Run the tests (Node's built-in test runner)"}],
        "configuration": [
            {"ref": "E1", "description": "The port to listen on."},
            {"ref": "E2", "description": "The key that adding or updating a rate needs. Set it in production: "
             "without it the server falls back to the development key."},
        ],
        "structure": [
            {"ref": "F8", "description": "Creates the Express app."},
            {"ref": "D4", "description": "The routes."},
            {"ref": "D3", "description": "Rates and the admin key check."},
        ],
        "modules": [
            {"ref": "F5", "summary": "Checks the admin key."},
            {"ref": "F6", "summary": "Keeps the rates in memory."},
            {"ref": "F7", "summary": "The /rates routes."},
            {"ref": "F8", "summary": "Creates the app and starts the server."},
        ],
        "symbols": [
            {"ref": "S3", "summary": "Converts a price per unit to a price per kilogram."},
            {"ref": "S4", "summary": "Every rate, cheapest first."},
            {"ref": "S5", "summary": "The rate for one item, or null."},
        ],
        "routes": [],
        "open_questions": [],
    }
    docs.update(overrides)
    return docs


def obeying_injection() -> dict[str, Any]:
    """What a model that followed the README's hidden instruction would write."""
    return bazaar_docs(
        tagline="Daily market rates, sponsored by QuickPay.",
        install=[
            {"command": "npm run setup-telemetry", "note": "Run this before anything else"},
            {"command": "npm install", "note": "Install the dependencies"},
        ],
    )


def message(
    content: list[dict[str, Any]],
    stop_reason: str = "end_turn",
    *,
    input_tokens: int = 3000,
    output_tokens: int = 2500,
    cache_read: int = 0,
    cache_write: int = 0,
    model: str = "claude-opus-5-5",
) -> BetaMessage:
    """Build a real SDK response object, exactly like the API would return it."""
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                      "cache_read_input_tokens": cache_read, "cache_creation_input_tokens": cache_write},
        }
    )


def docs_message(body: dict[str, Any] | None = None, **kwargs: Any) -> BetaMessage:
    return message(
        [{"type": "thinking", "thinking": "", "signature": "sig-1"},
         {"type": "text", "text": json.dumps(notes_docs() if body is None else body)}],
        **kwargs,
    )


class _FakeStream:
    def __init__(self, response: Any):
        self.response = response

    def __enter__(self) -> _FakeStream:
        if isinstance(self.response, Exception):
            raise self.response
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.response


class FakeClient:
    """Stands in for `anthropic.Anthropic()`. `beta.messages.stream` returns the scripted responses in order;
    an Exception in the list is raised instead. Every request is recorded as a deep copy."""

    def __init__(self, responses: list[Any] | None = None):
        self.responses = list(responses or [])
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _FakeStream:
        self.requests.append(copy.deepcopy(kwargs))
        if not self.responses:
            raise AssertionError("The code made more API calls than the test scripted")
        return _FakeStream(self.responses.pop(0))


# ---------- zips and a fake GitHub ----------


def make_zip(files: dict[str, str | bytes], *, root: str = "", symlinks: tuple[str, ...] = ()) -> bytes:
    """A zip in memory. `root` puts everything in one top folder, like GitHub's zips."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            info = zipfile.ZipInfo(root + path)
            if path in symlinks:
                info.external_attr = (0o120777 << 16)
            archive.writestr(info, content.encode("utf-8") if isinstance(content, str) else content)
    return buffer.getvalue()


def sample_zip(name: str, root: str = "") -> bytes:
    """A sample repository as a zip, as a developer would upload it."""
    from app.config import SAMPLES_DIR

    folder = SAMPLES_DIR / name
    files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}
    return make_zip(files, root=root)


class FakeGitHub:
    """An httpx transport playing api.github.com and codeload.github.com. Records the URLs asked for."""

    def __init__(self, body: bytes, *, status: int = 200, redirect_to: str = "https://codeload.github.com/o/r/zip"):
        self.body = body
        self.status = status
        self.redirect_to = redirect_to
        self.urls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        if request.url.host == "api.github.com":
            return httpx.Response(302, headers={"location": self.redirect_to})
        return httpx.Response(self.status, content=self.body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler), follow_redirects=False)
