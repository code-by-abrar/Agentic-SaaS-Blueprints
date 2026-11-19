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

# Most severe first. The order is used for sorting and for the severity threshold.
SEVERITIES = ("high", "medium", "low")


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str
    max_diff_chars: int
    max_comments: int
    min_severity: str
    db_path: Path
    samples_dir: Path

    @property
    def fallbacks_enabled(self) -> bool:
        return self.model in FALLBACK_CAPABLE_MODELS


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    value = int(raw) if raw else default
    if value < 1:
        raise ValueError(f"{name} must be 1 or more, got {value}")
    return value


def load_settings() -> Settings:
    effort = os.getenv("CR_EFFORT", "high")
    if effort not in VALID_EFFORTS:
        raise ValueError(f"CR_EFFORT must be one of {sorted(VALID_EFFORTS)}, got {effort!r}")
    min_severity = os.getenv("CR_MIN_SEVERITY", "low")
    if min_severity not in SEVERITIES:
        raise ValueError(f"CR_MIN_SEVERITY must be one of {list(SEVERITIES)}, got {min_severity!r}")

    return Settings(
        model=os.getenv("CR_MODEL", "claude-opus-5-5"),
        effort=effort,
        max_diff_chars=_env_int("CR_MAX_DIFF_CHARS", 200_000),
        max_comments=_env_int("CR_MAX_COMMENTS", 20),
        min_severity=min_severity,
        db_path=Path(os.getenv("CR_DB_PATH", str(MVP_DIR / "data" / "reviews.db"))),
        samples_dir=Path(os.getenv("CR_SAMPLES_DIR", str(MVP_DIR / "samples"))),
    )
