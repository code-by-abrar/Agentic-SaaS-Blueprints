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

# Models that support the newest web tool versions (web_search_20260209 and
# web_fetch_20260209). With these, Claude can filter search results with code
# before they reach its context, which saves tokens. Other models get the basic
# versions (see `web_tool_types`).
DYNAMIC_FILTERING_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-fable-5",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-opus-4-8",
        "claude-opus-4-7",
        "claude-opus-4-6",
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "claude-sonnet-4-6",
    }
)

VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})

# Hard upper limits, so a typo in .env can't start a very expensive run.
MAX_SUBQUESTIONS_LIMIT = 8
MAX_TOOL_USES_LIMIT = 20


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
# used only to show an estimated cost per report. Prices change, so check the page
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
WEB_SEARCH_PRICE_PER_SEARCH = 10.00 / 1000  # $10 per 1,000 searches. Web fetch has no extra fee.


def web_tool_types(model: str) -> tuple[str, str]:
    """(web_search type, web_fetch type) for a model."""
    if model in DYNAMIC_FILTERING_MODELS:
        return "web_search_20260209", "web_fetch_20260209"
    return "web_search_20250305", "web_fetch_20250910"


@dataclass(frozen=True)
class Settings:
    model: str  # planner and writer
    worker_model: str  # research workers
    planner_effort: str
    worker_effort: str
    writer_effort: str
    max_subquestions: int
    max_searches_per_task: int
    max_fetches_per_task: int
    max_page_tokens: int
    max_findings_per_task: int
    max_continuations: int
    parallel_tasks: int
    allowed_domains: tuple[str, ...]
    blocked_domains: tuple[str, ...]
    db_path: Path

    def __post_init__(self) -> None:
        for name in ("planner_effort", "worker_effort", "writer_effort"):
            value = getattr(self, name)
            if value not in VALID_EFFORTS:
                raise ValueError(f"{name} must be one of {sorted(VALID_EFFORTS)}, got {value!r}")
        if not 1 <= self.max_subquestions <= MAX_SUBQUESTIONS_LIMIT:
            raise ValueError(f"max_subquestions must be between 1 and {MAX_SUBQUESTIONS_LIMIT}")
        for name in ("max_searches_per_task", "max_fetches_per_task"):
            if not 1 <= getattr(self, name) <= MAX_TOOL_USES_LIMIT:
                raise ValueError(f"{name} must be between 1 and {MAX_TOOL_USES_LIMIT}")
        for name in ("max_page_tokens", "max_findings_per_task", "parallel_tasks"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be 1 or more")
        if self.max_continuations < 0:
            raise ValueError("max_continuations must be 0 or more")
        if self.allowed_domains and self.blocked_domains:
            raise ValueError("Set allowed domains or blocked domains, not both")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


def _env_domains(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    return tuple(d.strip().lower() for d in raw.split(",") if d.strip())


def load_settings() -> Settings:
    model = os.getenv("DR_MODEL", "claude-opus-5-5")
    try:
        return Settings(
            model=model,
            worker_model=os.getenv("DR_WORKER_MODEL") or model,
            planner_effort=os.getenv("DR_PLANNER_EFFORT", "medium"),
            worker_effort=os.getenv("DR_WORKER_EFFORT", "medium"),
            writer_effort=os.getenv("DR_WRITER_EFFORT", "high"),
            max_subquestions=_env_int("DR_MAX_SUBQUESTIONS", 4),
            max_searches_per_task=_env_int("DR_MAX_SEARCHES_PER_TASK", 5),
            max_fetches_per_task=_env_int("DR_MAX_FETCHES_PER_TASK", 5),
            max_page_tokens=_env_int("DR_MAX_PAGE_TOKENS", 15000),
            max_findings_per_task=_env_int("DR_MAX_FINDINGS_PER_TASK", 8),
            max_continuations=_env_int("DR_MAX_CONTINUATIONS", 3),
            parallel_tasks=_env_int("DR_PARALLEL_TASKS", 3),
            allowed_domains=_env_domains("DR_ALLOWED_DOMAINS"),
            blocked_domains=_env_domains("DR_BLOCKED_DOMAINS"),
            db_path=Path(os.getenv("DR_DB_PATH", str(MVP_DIR / "data" / "research.db"))),
        )
    except ValueError as exc:
        # Name the environment variables, not the field names, in the error.
        raise ValueError(f"Invalid DR_* setting in .env: {exc}") from exc
