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

# Who the README is written for. The API reference is the same for both.
AUDIENCES: dict[str, str] = {
    "users": "people who want to install, run and use the project. Lead with what it does and how to start it.",
    "contributors": "developers who will change the code. Also explain how the code is organised and how to "
    "run the tests.",
}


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
# used only to show an estimated cost per run. Prices change, so check the page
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
    effort: str
    # Repository limits. They protect the server (zip bombs, huge repos) and your bill.
    max_upload_bytes: int  # the zip upload, and a GitHub download
    max_files: int  # files kept from one repository
    max_file_bytes: int  # bigger files are skipped (generated code, data, minified bundles)
    max_repo_chars: int  # all kept text together
    # How much of the repository goes into the prompt. Files that don't fit are
    # described by their signatures only (see context.py).
    max_context_chars: int
    # Symbols without a docstring that get an AI-written summary, at most.
    max_symbols: int
    # Allow "paste a public GitHub URL" (the server downloads the repository).
    allow_github: bool
    db_path: Path

    def __post_init__(self) -> None:
        if self.effort not in VALID_EFFORTS:
            raise ValueError(f"effort must be one of {sorted(VALID_EFFORTS)}, got {self.effort!r}")
        minimums = {
            "max_upload_bytes": 1024,
            "max_files": 1,
            "max_file_bytes": 1024,
            "max_repo_chars": 10_000,
            "max_context_chars": 10_000,
            "max_symbols": 0,
        }
        for name, minimum in minimums.items():
            if getattr(self, name) < minimum:
                raise ValueError(f"{name} must be {minimum} or more")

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


def load_settings() -> Settings:
    try:
        return Settings(
            model=os.getenv("DOCS_MODEL", "claude-opus-5-5"),
            effort=os.getenv("DOCS_EFFORT", "medium"),
            max_upload_bytes=_env_int("DOCS_MAX_UPLOAD_MB", 20) * 1024 * 1024,
            max_files=_env_int("DOCS_MAX_FILES", 2000),
            max_file_bytes=_env_int("DOCS_MAX_FILE_KB", 200) * 1024,
            max_repo_chars=_env_int("DOCS_MAX_REPO_CHARS", 5_000_000),
            max_context_chars=_env_int("DOCS_MAX_CONTEXT_CHARS", 240_000),
            max_symbols=_env_int("DOCS_MAX_SYMBOLS", 300),
            allow_github=_env_bool("DOCS_ALLOW_GITHUB", True),
            db_path=Path(os.getenv("DOCS_DB_PATH", str(MVP_DIR / "data" / "docs.db"))),
        )
    except ValueError as exc:
        # Name the environment variables, not the field names, in the error.
        raise ValueError(f"Invalid DOCS_* setting in .env: {exc}") from exc
