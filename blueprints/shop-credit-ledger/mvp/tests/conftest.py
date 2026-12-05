from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.agent import LedgerAgent
from app.config import Settings
from app.db import Database
from app.tools import ToolExecutor
from tests.fakes import FakeClient

MVP_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="medium",
        max_turns=8,
        shop_name="Corner General Store",
        confirm_above=10_000,
        max_entry=500_000,
        duplicate_window_minutes=10,
        reminder_cooldown_days=3,
        utc_offset_hours=5.0,
        db_path=tmp_path / "test.db",
        seed_path=MVP_DIR / "data" / "seed_ledger.json",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    database.seed(settings.seed_path)
    return database


@pytest.fixture
def executor(settings: Settings, db: Database) -> ToolExecutor:
    return ToolExecutor(db, settings, db.create_conversation(), source_text="test message")


@pytest.fixture
def make_agent(settings: Settings, db: Database):
    """make_agent([responses...], **setting_overrides) -> (agent, fake_client)"""

    def _make(responses: list, **overrides) -> tuple[LedgerAgent, FakeClient]:
        client = FakeClient(responses)
        return LedgerAgent(client, replace(settings, **overrides), db), client

    return _make
