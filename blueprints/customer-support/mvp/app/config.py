"""Runtime settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MVP_DIR = Path(__file__).resolve().parent.parent

# Models that accept the server-side `fallbacks` parameter. When a request is
# declined by a safety classifier, the API retries it on a fallback model inside
# the same call. Haiku models do not support it, so we only send it to these.
FALLBACK_CAPABLE_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)

VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str
    max_turns: int
    company_name: str
    refund_auto_approve_limit: float
    refund_window_days: int
    db_path: Path
    kb_dir: Path
    seed_path: Path

    @property
    def fallbacks_enabled(self) -> bool:
        return self.model in FALLBACK_CAPABLE_MODELS


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw else default


def load_settings() -> Settings:
    effort = os.getenv("CS_EFFORT", "medium")
    if effort not in VALID_EFFORTS:
        raise ValueError(f"CS_EFFORT must be one of {sorted(VALID_EFFORTS)}, got {effort!r}")

    return Settings(
        model=os.getenv("CS_MODEL", "claude-opus-5-5"),
        effort=effort,
        max_turns=_env_int("CS_MAX_TURNS", 8),
        company_name=os.getenv("CS_COMPANY_NAME", "Acme Store"),
        refund_auto_approve_limit=_env_float("CS_REFUND_AUTO_APPROVE_LIMIT", 50.0),
        refund_window_days=_env_int("CS_REFUND_WINDOW_DAYS", 30),
        db_path=Path(os.getenv("CS_DB_PATH", str(MVP_DIR / "data" / "support.db"))),
        kb_dir=Path(os.getenv("CS_KB_DIR", str(MVP_DIR / "knowledge_base"))),
        seed_path=Path(os.getenv("CS_SEED_PATH", str(MVP_DIR / "data" / "seed_orders.json"))),
    )
