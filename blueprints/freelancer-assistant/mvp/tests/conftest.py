from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.profile import load_profile
from app.service import FreelanceService, InlineExecutor
from tests.fakes import NOW, PROFILE, FakeClient


class Clock:
    """A clock the test can move: clock.now = datetime(...)."""

    def __init__(self, now: datetime = NOW):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="medium",
        follow_up_effort="low",
        follow_up_days=(3, 7),
        skip_weekends=True,
        max_proposal_chars=3000,
        max_follow_up_chars=800,
        max_post_chars=20_000,
        db_path=tmp_path / "test.db",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    return database


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def make_service(settings: Settings, db: Database, clock: Clock):
    """make_service(responses, with_profile=True, **setting_overrides) -> (service, fake_client).

    Background work runs inline, so create() returns after the analysis has finished.
    """

    def _make(responses=None, with_profile=True, **overrides):
        client = FakeClient(responses)
        service = FreelanceService(
            lambda: client, replace(settings, **overrides), db, executor=InlineExecutor(), clock=clock
        )
        if with_profile:
            service.save_profile(load_profile(PROFILE))
        return service, client

    return _make


@pytest.fixture
def make_app(settings: Settings, clock: Clock):
    """make_app(responses, **setting_overrides) -> (TestClient, fake_client). No profile is saved."""

    def _make(responses=None, **overrides):
        client = FakeClient(responses)
        app = create_app(replace(settings, **overrides), client=client, executor=InlineExecutor(), clock=clock)
        return TestClient(app), client

    return _make
