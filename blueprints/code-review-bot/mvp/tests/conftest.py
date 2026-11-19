from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.config import Settings
from app.reviewer import Reviewer
from tests.fakes import FakeClient

MVP_DIR = Path(__file__).resolve().parent.parent
SAMPLES = MVP_DIR / "samples"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Built explicitly (not from env vars) so tests behave the same on every machine.
    return Settings(
        model="claude-opus-5-5",
        effort="high",
        max_diff_chars=200_000,
        max_comments=20,
        min_severity="low",
        db_path=tmp_path / "reviews.db",
        samples_dir=SAMPLES,
    )


@pytest.fixture
def make_reviewer(settings: Settings):
    """make_reviewer([responses...], **setting_overrides) -> (reviewer, fake_client)"""

    def _make(responses: list, **overrides) -> tuple[Reviewer, FakeClient]:
        client = FakeClient(responses)
        return Reviewer(client, replace(settings, **overrides)), client

    return _make


def sample(name: str) -> str:
    return (SAMPLES / f"{name}.diff").read_text(encoding="utf-8")
