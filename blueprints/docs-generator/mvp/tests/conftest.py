from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import SAMPLES_DIR, Settings
from app.db import Database
from app.facts import RepoFacts, extract
from app.ingest import Snapshot, read_dir
from app.main import create_app
from app.service import DocsService, InlineExecutor
from tests.fakes import FakeClient


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="medium",
        max_upload_bytes=2 * 1024 * 1024,
        max_files=2000,
        max_file_bytes=200 * 1024,
        max_repo_chars=5_000_000,
        max_context_chars=240_000,
        max_symbols=300,
        allow_github=True,
        db_path=tmp_path / "test.db",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    return database


def load_sample(name: str, settings: Settings) -> tuple[Snapshot, RepoFacts]:
    snapshot = read_dir(SAMPLES_DIR / name, settings)
    return snapshot, extract(snapshot)


@pytest.fixture
def notes_api(settings: Settings) -> tuple[Snapshot, RepoFacts]:
    return load_sample("notes-api", settings)


@pytest.fixture
def bazaar(settings: Settings) -> tuple[Snapshot, RepoFacts]:
    return load_sample("bazaar-rates-js", settings)


@pytest.fixture
def make_service(settings: Settings, db: Database):
    """make_service(responses, github=None, **setting_overrides) -> (service, fake_client).

    Background work runs inline, so create_* returns after the run has finished.
    """

    def _make(responses=None, github=None, **overrides):
        client = FakeClient(responses)
        extra = {"github_client_factory": github.client} if github else {}
        service = DocsService(lambda: client, replace(settings, **overrides), db, executor=InlineExecutor(), **extra)
        return service, client

    return _make


@pytest.fixture
def make_app(settings: Settings):
    """make_app(responses, github=None, **setting_overrides) -> (TestClient, fake_client)."""

    def _make(responses=None, github=None, **overrides):
        client = FakeClient(responses)
        app = create_app(replace(settings, **overrides), client=client, executor=InlineExecutor(),
                         github_client_factory=github.client if github else None)
        return TestClient(app), client

    return _make
