"""Runtime settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta, timezone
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
    shop_name: str
    # Entries above this amount wait for the shopkeeper to confirm them in the UI.
    confirm_above: int
    # Hard upper limit for one entry. Anything larger is almost always a typo.
    max_entry: int
    # Same customer, same type, same amount within this window = possible duplicate.
    duplicate_window_minutes: int
    # At most one reminder per customer in this many days.
    reminder_cooldown_days: int
    # The shop's local time zone, as a fixed offset (Pakistan: +5, no daylight saving).
    utc_offset_hours: float
    db_path: Path
    seed_path: Path

    @property
    def fallbacks_enabled(self) -> bool:
        return self.model in FALLBACK_CAPABLE_MODELS

    @property
    def local_tz(self) -> timezone:
        return timezone(timedelta(hours=self.utc_offset_hours))


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw else default


def load_settings() -> Settings:
    effort = os.getenv("LEDGER_EFFORT", "medium")
    if effort not in VALID_EFFORTS:
        raise ValueError(f"LEDGER_EFFORT must be one of {sorted(VALID_EFFORTS)}, got {effort!r}")

    return Settings(
        model=os.getenv("LEDGER_MODEL", "claude-opus-5-5"),
        effort=effort,
        max_turns=_env_int("LEDGER_MAX_TURNS", 8),
        shop_name=os.getenv("LEDGER_SHOP_NAME", "Corner General Store"),
        confirm_above=_env_int("LEDGER_CONFIRM_ABOVE", 10_000),
        max_entry=_env_int("LEDGER_MAX_ENTRY", 500_000),
        duplicate_window_minutes=_env_int("LEDGER_DUPLICATE_WINDOW_MINUTES", 10),
        reminder_cooldown_days=_env_int("LEDGER_REMINDER_COOLDOWN_DAYS", 3),
        utc_offset_hours=_env_float("LEDGER_UTC_OFFSET_HOURS", 5.0),
        db_path=Path(os.getenv("LEDGER_DB_PATH", str(MVP_DIR / "data" / "ledger.db"))),
        seed_path=Path(os.getenv("LEDGER_SEED_PATH", str(MVP_DIR / "data" / "seed_ledger.json"))),
    )
