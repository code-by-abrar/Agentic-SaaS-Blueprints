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
WHISPER_DEVICES = frozenset({"cpu", "cuda", "auto"})

# Languages the caller can pick in the UI. "auto" lets speech-to-text guess,
# which is unreliable on a 3-second clip, so the UI defaults to the business's language.
CALLER_LANGUAGES = frozenset({"auto", "en", "ur"})

# Audio the browser sends: MediaRecorder gives .webm (Chrome, Firefox) or .mp4 (Safari).
# faster-whisper decodes with PyAV, which bundles FFmpeg, so no FFmpeg install is needed.
AUDIO_EXTENSIONS = frozenset({".webm", ".ogg", ".opus", ".mp4", ".m4a", ".wav", ".mp3"})

# Hard upper limits, so a typo in .env can't allow something silly.
MAX_TURNS_LIMIT = 200
MAX_TOOL_ROUNDS_LIMIT = 12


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
# used only to show an estimated cost per call. Prices change, so check the page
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
    business_file: Path  # services, prices, opening hours, bays (see samples/)
    # Speech-to-text (runs on this machine; audio never goes to the Claude API).
    whisper_model: str  # tiny, base, small, medium, large-v3, or a local model folder
    whisper_device: str  # cpu, cuda or auto
    whisper_compute_type: str  # int8 is fast on CPU; float16 on a GPU
    whisper_cache_dir: Path  # where the speech model is downloaded on first use
    # Limits for one call
    max_audio_seconds: int  # one caller turn (hold-to-talk clip)
    max_upload_kb: int
    max_turns: int  # caller turns per call
    max_tool_rounds: int  # model requests per caller turn
    max_caller_chars: int  # one caller turn, typed or transcribed
    max_reply_chars: int  # longer replies are sent back to be shortened: callers can't skim speech
    hold_minutes: int  # how long a held slot stays reserved while the caller decides
    keep_audio: bool  # by default each clip is deleted as soon as it is transcribed
    db_path: Path
    upload_dir: Path

    def __post_init__(self) -> None:
        if self.effort not in VALID_EFFORTS:
            raise ValueError(f"effort must be one of {sorted(VALID_EFFORTS)}, got {self.effort!r}")
        if self.whisper_device not in WHISPER_DEVICES:
            raise ValueError(f"whisper_device must be one of {sorted(WHISPER_DEVICES)}, got {self.whisper_device!r}")
        for name in ("max_audio_seconds", "max_upload_kb", "max_turns", "max_tool_rounds", "max_caller_chars",
                     "max_reply_chars", "hold_minutes"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be 1 or more")
        if self.max_turns > MAX_TURNS_LIMIT:
            raise ValueError(f"max_turns must be at most {MAX_TURNS_LIMIT}")
        if self.max_tool_rounds > MAX_TOOL_ROUNDS_LIMIT:
            raise ValueError(f"max_tool_rounds must be at most {MAX_TOOL_ROUNDS_LIMIT}")

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_kb * 1000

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
    data_dir = MVP_DIR / "data"
    try:
        return Settings(
            model=os.getenv("RECEPTION_MODEL", "claude-opus-5-5"),
            # Low effort: a phone reply has to come back in a couple of seconds, and
            # booking a slot is not a hard reasoning task. See ../07-cost.md.
            effort=os.getenv("RECEPTION_EFFORT", "low"),
            business_file=Path(
                os.getenv("RECEPTION_BUSINESS_FILE") or str(MVP_DIR / "samples" / "raftaar-auto-care.json")
            ),
            whisper_model=os.getenv("RECEPTION_WHISPER_MODEL", "small"),
            whisper_device=os.getenv("RECEPTION_WHISPER_DEVICE", "cpu"),
            whisper_compute_type=os.getenv("RECEPTION_WHISPER_COMPUTE_TYPE", "int8"),
            whisper_cache_dir=Path(os.getenv("RECEPTION_WHISPER_CACHE_DIR", str(data_dir / "models"))),
            max_audio_seconds=_env_int("RECEPTION_MAX_AUDIO_SECONDS", 30),
            max_upload_kb=_env_int("RECEPTION_MAX_UPLOAD_KB", 2000),
            max_turns=_env_int("RECEPTION_MAX_TURNS", 40),
            max_tool_rounds=_env_int("RECEPTION_MAX_TOOL_ROUNDS", 6),
            max_caller_chars=_env_int("RECEPTION_MAX_CALLER_CHARS", 1000),
            max_reply_chars=_env_int("RECEPTION_MAX_REPLY_CHARS", 450),
            hold_minutes=_env_int("RECEPTION_HOLD_MINUTES", 10),
            keep_audio=_env_bool("RECEPTION_KEEP_AUDIO", False),
            db_path=Path(os.getenv("RECEPTION_DB_PATH", str(data_dir / "reception.db"))),
            upload_dir=Path(os.getenv("RECEPTION_UPLOAD_DIR", str(data_dir / "uploads"))),
        )
    except ValueError as exc:
        # Name the environment variables, not the field names, in the error.
        raise ValueError(f"Invalid RECEPTION_* setting in .env: {exc}") from exc
