"""Runtime settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MVP_DIR = Path(__file__).resolve().parent.parent
SAMPLES_DIR = MVP_DIR / "samples"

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

# The language of the short "why this score" explanation. The proposal itself is
# always written in the job post's language, because the client reads it.
EXPLAIN_LANGUAGES: dict[str, str] = {
    "en": "English",
    "roman-ur": "Roman Urdu (Urdu written in Latin letters)",
    "ur": "Urdu, in Urdu script",
}

# Hard upper limits, so a typo in .env can't allow something silly.
MAX_FOLLOW_UPS_LIMIT = 3
MAX_FOLLOW_UP_DAY = 60


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens. `cache_write` is the 5-minute prompt cache write price."""

    input: float
    cache_write: float
    cache_read: float
    output: float
    # Some models charge more when one request's prompt (input + cache reads +
    # cache writes) is over a threshold.
    long_prompt_threshold: int | None = None
    long_prompt: Price | None = None

    def for_prompt(self, prompt_tokens: int) -> Price:
        if self.long_prompt and self.long_prompt_threshold and prompt_tokens > self.long_prompt_threshold:
            return self.long_prompt
        return self


# List prices from November 2026 (platform.claude.com/docs/en/about-claude/pricing),
# used only to show an estimated cost per job. Prices change, so check the page
# and update this table. A model missing from it shows "cost unknown", never a guess.
PRICES: dict[str, Price] = {
    "claude-opus-5-5": Price(input=4.00, cache_write=5.00, cache_read=0.20, output=20.00),
    "claude-sonnet-5-5": Price(input=2.00, cache_write=2.50, cache_read=0.10, output=10.00),
    "claude-haiku-5-5": Price(
        input=0.10,
        cache_write=0.125,
        cache_read=0.01,
        output=0.50,
        long_prompt_threshold=100_000,
        long_prompt=Price(input=0.50, cache_write=0.625, cache_read=0.05, output=2.50),
    ),
}


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str  # for the job analysis + proposal call
    follow_up_effort: str  # for the short follow-up message call
    # Follow-up reminders: days after the proposal was sent, e.g. (3, 7).
    follow_up_days: tuple[int, ...]
    # Move a reminder that lands on Saturday or Sunday to the next Monday.
    skip_weekends: bool
    # Proposals longer than this can't be marked as sent. Short proposals get read.
    max_proposal_chars: int
    max_follow_up_chars: int
    max_post_chars: int
    db_path: Path

    def __post_init__(self) -> None:
        for name in ("effort", "follow_up_effort"):
            if getattr(self, name) not in VALID_EFFORTS:
                raise ValueError(f"{name} must be one of {sorted(VALID_EFFORTS)}, got {getattr(self, name)!r}")
        if not 1 <= len(self.follow_up_days) <= MAX_FOLLOW_UPS_LIMIT:
            raise ValueError(f"follow_up_days needs 1 to {MAX_FOLLOW_UPS_LIMIT} values")
        if list(self.follow_up_days) != sorted(set(self.follow_up_days)):
            raise ValueError("follow_up_days must be increasing, without repeats")
        if not all(1 <= d <= MAX_FOLLOW_UP_DAY for d in self.follow_up_days):
            raise ValueError(f"each follow-up day must be between 1 and {MAX_FOLLOW_UP_DAY}")
        for name in ("max_proposal_chars", "max_follow_up_chars", "max_post_chars"):
            if getattr(self, name) < 100:
                raise ValueError(f"{name} must be 100 or more")

    @property
    def fallbacks_enabled(self) -> bool:
        return self.model in FALLBACK_CAPABLE_MODELS


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if not raw:
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def _env_days(name: str, default: tuple[int, ...]) -> tuple[int, ...]:
    raw = os.getenv(name)
    if not raw:
        return default
    return tuple(int(part) for part in raw.split(",") if part.strip())


def load_settings() -> Settings:
    try:
        return Settings(
            model=os.getenv("FREELANCE_MODEL", "claude-opus-5-5"),
            effort=os.getenv("FREELANCE_EFFORT", "medium"),
            follow_up_effort=os.getenv("FREELANCE_FOLLOW_UP_EFFORT", "low"),
            follow_up_days=_env_days("FREELANCE_FOLLOW_UP_DAYS", (3, 7)),
            skip_weekends=_env_bool("FREELANCE_SKIP_WEEKENDS", True),
            max_proposal_chars=_env_int("FREELANCE_MAX_PROPOSAL_CHARS", 3000),
            max_follow_up_chars=_env_int("FREELANCE_MAX_FOLLOW_UP_CHARS", 800),
            max_post_chars=_env_int("FREELANCE_MAX_POST_CHARS", 20_000),
            db_path=Path(os.getenv("FREELANCE_DB_PATH", str(MVP_DIR / "data" / "freelance.db"))),
        )
    except ValueError as exc:
        # Name the environment variables, not the field names, in the error.
        raise ValueError(f"Invalid FREELANCE_* setting in .env: {exc}") from exc
