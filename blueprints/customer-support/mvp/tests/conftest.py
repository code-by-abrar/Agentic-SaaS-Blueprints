from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.agent import SupportAgent
from app.config import Settings
from app.db import Database
from app.kb import KnowledgeBase
from tests.fakes import FakeClient

MVP_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="medium",
        max_turns=8,
        company_name="Acme Store",
        refund_auto_approve_limit=50.0,
        refund_window_days=30,
        db_path=tmp_path / "test.db",
        kb_dir=MVP_DIR / "knowledge_base",
        seed_path=MVP_DIR / "data" / "seed_orders.json",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.init()
    database.seed_orders(settings.seed_path)
    return database


@pytest.fixture(scope="session")
def kb() -> KnowledgeBase:
    return KnowledgeBase.from_directory(MVP_DIR / "knowledge_base")


@pytest.fixture
def make_agent(settings: Settings, db: Database, kb: KnowledgeBase):
    """make_agent([responses...], **setting_overrides) -> (agent, fake_client)"""

    def _make(responses: list, **overrides) -> tuple[SupportAgent, FakeClient]:
        client = FakeClient(responses)
        return SupportAgent(client, replace(settings, **overrides), db, kb), client

    return _make
