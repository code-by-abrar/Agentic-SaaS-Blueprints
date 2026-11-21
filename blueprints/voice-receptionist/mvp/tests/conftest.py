from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.business import Business, load_business
from app.config import MVP_DIR, Settings
from app.db import Database
from app.main import create_app
from app.service import CallService
from app.tools import ToolBox, TurnContext
from tests.fakes import Clock, FakeClient, FakeSTT

SAMPLE = MVP_DIR / "samples" / "raftaar-auto-care.json"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="low",
        business_file=SAMPLE,
        whisper_model="tiny",
        whisper_device="cpu",
        whisper_compute_type="int8",
        whisper_cache_dir=tmp_path / "models",
        max_audio_seconds=30,
        max_upload_kb=200,
        max_turns=40,
        max_tool_rounds=6,
        max_caller_chars=1000,
        max_reply_chars=450,
        hold_minutes=10,
        keep_audio=False,
        db_path=tmp_path / "test.db",
        upload_dir=tmp_path / "uploads",
    )


@pytest.fixture
def business() -> Business:
    return load_business(SAMPLE)


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    return database


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def toolbox(db: Database, business: Business, settings: Settings) -> ToolBox:
    return ToolBox(db, business, settings)


@pytest.fixture
def new_call(db: Database, clock: Clock):
    """new_call() -> call_id, for tool tests that need a call row."""
    return lambda: db.create_call("en", clock())


@pytest.fixture
def ctx(clock: Clock):
    """ctx(call_id, turn_no=1) -> TurnContext at the clock's current time."""
    return lambda call_id, turn_no=1: TurnContext(call_id=call_id, turn_no=turn_no, now=clock())


@pytest.fixture
def make_service(settings: Settings, db: Database, business: Business, clock: Clock):
    """make_service(responses, heard, **setting_overrides) -> (service, fake_client, fake_stt)"""

    def _make(responses=None, heard=None, **overrides):
        client = FakeClient(responses)
        stt = FakeSTT(heard)
        service = CallService(lambda: client, replace(settings, **overrides), db, business, stt, clock=clock)
        return service, client, stt

    return _make


@pytest.fixture
def make_app(settings: Settings, clock: Clock):
    """make_app(responses, heard, **setting_overrides) -> (TestClient, fake_client, fake_stt)"""

    def _make(responses=None, heard=None, **overrides):
        client = FakeClient(responses)
        stt = FakeSTT(heard)
        app = create_app(replace(settings, **overrides), client=client, stt=stt, clock=clock)
        return TestClient(app), client, stt

    return _make
