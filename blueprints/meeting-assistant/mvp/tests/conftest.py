from __future__ import annotations

import io
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.service import InlineExecutor, MeetingService
from tests.fakes import MEETING_DATE, VTT, FakeClient, FakeTranscriber


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="medium",
        whisper_model="tiny",
        whisper_device="cpu",
        whisper_compute_type="int8",
        whisper_cache_dir=tmp_path / "models",
        max_upload_mb=1,
        max_audio_minutes=120,
        max_transcript_chars=300_000,
        max_action_items=25,
        keep_audio=False,
        db_path=tmp_path / "test.db",
        upload_dir=tmp_path / "uploads",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    return database


@pytest.fixture
def make_service(settings: Settings, db: Database):
    """make_service(responses, transcripts, **setting_overrides) -> (service, fake_client, fake_transcriber).

    Background work runs inline, so create() returns after the job has finished.
    """

    def _make(responses=None, transcripts=None, **overrides):
        client = FakeClient(responses)
        transcriber = FakeTranscriber(transcripts)
        service = MeetingService(
            lambda: client, replace(settings, **overrides), db, transcriber, executor=InlineExecutor()
        )
        return service, client, transcriber

    return _make


@pytest.fixture
def upload_transcript():
    """upload_transcript(service, text=VTT, filename='sync.vtt', **fields) -> meeting_id"""

    def _upload(service, text: str = VTT, filename: str = "sync.vtt", **fields):
        values = {
            "title": "",
            "meeting_date": date.fromisoformat(MEETING_DATE),
            "attendees": [],
            "language": "auto",
            "notes_language": "en",
        }
        values.update(fields)
        return service.create(filename=filename, source=io.BytesIO(text.encode()), **values)

    return _upload


@pytest.fixture
def make_app(settings: Settings):
    """make_app(responses, transcripts, **setting_overrides) -> (TestClient, fake_client, fake_transcriber)"""

    def _make(responses=None, transcripts=None, **overrides):
        client = FakeClient(responses)
        transcriber = FakeTranscriber(transcripts)
        app = create_app(
            replace(settings, **overrides), client=client, transcriber=transcriber, executor=InlineExecutor()
        )
        return TestClient(app), client, transcriber

    return _make
