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

# Audio formats the speech-to-text step can read. faster-whisper decodes audio
# with PyAV, which bundles FFmpeg, so no separate FFmpeg install is needed.
# .ogg/.opus covers WhatsApp voice notes; .mp4/.webm covers screen recordings.
AUDIO_EXTENSIONS = frozenset({".mp3", ".m4a", ".mp4", ".wav", ".ogg", ".opus", ".webm", ".flac", ".aac"})
# Transcript files exported by meeting tools (WebVTT, SubRip) or written by hand.
TRANSCRIPT_EXTENSIONS = frozenset({".vtt", ".srt", ".txt"})
MAX_TRANSCRIPT_FILE_BYTES = 5_000_000

# The language the notes are written in. Quotes always stay in the meeting's own words.
NOTES_LANGUAGES: dict[str, str] = {
    "en": "English",
    "ur": "Urdu, in Urdu script",
    "roman-ur": "Roman Urdu (Urdu written in Latin letters)",
    "same": "the main language of the meeting",
}

# Hard upper limits, so a typo in .env can't allow something silly.
MAX_ACTION_ITEMS_LIMIT = 50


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
# used only to show an estimated cost per meeting. Prices change, so check the page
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
    # Speech-to-text (runs on this machine; audio never goes to the Claude API).
    whisper_model: str  # tiny, base, small, medium, large-v3, or a local model folder
    whisper_device: str  # cpu, cuda or auto
    whisper_compute_type: str  # int8 is fast on CPU; float16 on a GPU
    whisper_cache_dir: Path  # where the speech model is downloaded on first use
    # Limits
    max_upload_mb: int
    max_audio_minutes: int
    # Roughly 4 characters per token for English; Roman Urdu and Urdu use more tokens per character.
    max_transcript_chars: int
    max_action_items: int
    # Privacy: by default the audio file is deleted as soon as it is transcribed.
    keep_audio: bool
    db_path: Path
    upload_dir: Path

    def __post_init__(self) -> None:
        if self.effort not in VALID_EFFORTS:
            raise ValueError(f"effort must be one of {sorted(VALID_EFFORTS)}, got {self.effort!r}")
        if self.whisper_device not in WHISPER_DEVICES:
            raise ValueError(f"whisper_device must be one of {sorted(WHISPER_DEVICES)}, got {self.whisper_device!r}")
        for name in ("max_upload_mb", "max_audio_minutes", "max_transcript_chars", "max_action_items"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be 1 or more")
        if self.max_action_items > MAX_ACTION_ITEMS_LIMIT:
            raise ValueError(f"max_action_items must be at most {MAX_ACTION_ITEMS_LIMIT}")

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1_000_000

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
            model=os.getenv("MEETING_MODEL", "claude-opus-5-5"),
            effort=os.getenv("MEETING_EFFORT", "medium"),
            whisper_model=os.getenv("MEETING_WHISPER_MODEL", "small"),
            whisper_device=os.getenv("MEETING_WHISPER_DEVICE", "cpu"),
            whisper_compute_type=os.getenv("MEETING_WHISPER_COMPUTE_TYPE", "int8"),
            whisper_cache_dir=Path(os.getenv("MEETING_WHISPER_CACHE_DIR", str(data_dir / "models"))),
            max_upload_mb=_env_int("MEETING_MAX_UPLOAD_MB", 200),
            max_audio_minutes=_env_int("MEETING_MAX_AUDIO_MINUTES", 120),
            max_transcript_chars=_env_int("MEETING_MAX_TRANSCRIPT_CHARS", 300_000),
            max_action_items=_env_int("MEETING_MAX_ACTION_ITEMS", 25),
            keep_audio=_env_bool("MEETING_KEEP_AUDIO", False),
            db_path=Path(os.getenv("MEETING_DB_PATH", str(data_dir / "meetings.db"))),
            upload_dir=Path(os.getenv("MEETING_UPLOAD_DIR", str(data_dir / "uploads"))),
        )
    except ValueError as exc:
        # Name the environment variables, not the field names, in the error.
        raise ValueError(f"Invalid MEETING_* setting in .env: {exc}") from exc
