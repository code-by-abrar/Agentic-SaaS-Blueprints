from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.agent import CropAdvisorAgent
from app.config import Settings
from app.db import Database
from app.guide import Guide
from app.photos import prepare_photo
from app.tools import ToolExecutor
from tests.fakes import FakeClient, photo_bytes

MVP_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="high",
        max_turns=8,
        service_name="Crop Helper",
        max_image_bytes=8_000_000,
        max_image_edge=1568,
        max_images_per_message=3,
        max_photos_per_conversation=6,
        chemical_min_confidence="high",
        db_path=tmp_path / "test.db",
        guide_path=MVP_DIR / "data" / "crop_guide.json",
    )


@pytest.fixture
def guide(settings: Settings) -> Guide:
    return Guide.load(settings.guide_path)


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    return database


@pytest.fixture
def add_photo(db: Database, settings: Settings):
    """add_photo(conversation_id, color=...) -> photo_id"""

    def _add(conversation_id: str, color: tuple[int, int, int] = (60, 140, 60)) -> str:
        photo = prepare_photo(
            photo_bytes(color=color), max_bytes=settings.max_image_bytes, max_edge=settings.max_image_edge
        )
        return db.add_photo(conversation_id, photo)

    return _add


@pytest.fixture
def conversation(db: Database, add_photo) -> str:
    """A conversation that already has one photo."""
    conversation_id = db.create_conversation()
    add_photo(conversation_id)
    return conversation_id


@pytest.fixture
def executor(settings: Settings, db: Database, guide: Guide, conversation: str) -> ToolExecutor:
    return ToolExecutor(db, guide, settings, conversation, farmer_text="wheat leaves turning yellow")


@pytest.fixture
def make_agent(settings: Settings, db: Database, guide: Guide):
    """make_agent([responses...], **setting_overrides) -> (agent, fake_client)"""

    def _make(responses: list, **overrides) -> tuple[CropAdvisorAgent, FakeClient]:
        client = FakeClient(responses)
        return CropAdvisorAgent(client, replace(settings, **overrides), db, guide), client

    return _make
