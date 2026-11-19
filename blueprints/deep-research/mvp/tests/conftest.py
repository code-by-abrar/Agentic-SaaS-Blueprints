from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.config import Settings
from app.db import Database
from app.research import InlineExecutor, ResearchService
from tests.fakes import FakeClient

TODAY = "2026-11-18"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    # One worker at a time, so scripted responses are used in a predictable order.
    return Settings(
        model="claude-opus-5-5",
        worker_model="claude-opus-5-5",
        planner_effort="medium",
        worker_effort="medium",
        writer_effort="high",
        max_subquestions=4,
        max_searches_per_task=5,
        max_fetches_per_task=5,
        max_page_tokens=15000,
        max_findings_per_task=8,
        max_continuations=3,
        parallel_tasks=1,
        allowed_domains=(),
        blocked_domains=(),
        db_path=tmp_path / "test.db",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    return database


@pytest.fixture
def make_service(settings: Settings, db: Database):
    """make_service([responses...], workers=None, **setting_overrides) -> (service, fake_client)

    Background work runs inline, so `start()` returns after the job has finished.
    """

    def _make(responses: list | None = None, *, workers: dict | None = None, **overrides) -> tuple[ResearchService, FakeClient]:
        client = FakeClient(responses, workers=workers)
        service = ResearchService(
            client, replace(settings, **overrides), db, executor=InlineExecutor(), today=lambda: TODAY
        )
        return service, client

    return _make
