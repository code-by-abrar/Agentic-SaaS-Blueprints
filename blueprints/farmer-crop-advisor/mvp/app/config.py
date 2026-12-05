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

# Models that accept {"role": "system"} messages inside `messages`. We use them to
# pass expert answers to the agent on a channel the farmer can't imitate.
SYSTEM_MESSAGE_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-fable-5",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-opus-4-8",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    }
)

VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})
CONFIDENCE_LEVELS = ("low", "medium", "high")


@dataclass(frozen=True)
class Settings:
    model: str
    effort: str
    max_turns: int
    service_name: str
    # Upload limit per photo, before we shrink it. Phone photos are 2-6 MB.
    max_image_bytes: int
    # Photos are shrunk so the long edge is at most this many pixels. Image
    # tokens grow with pixel area, so this is the main cost control for vision.
    max_image_edge: int
    max_images_per_message: int
    # Every photo in a conversation is sent again on each follow-up message.
    max_photos_per_conversation: int
    # Spray (chemical) advice is shown only at or above this confidence.
    chemical_min_confidence: str
    db_path: Path
    guide_path: Path

    @property
    def fallbacks_enabled(self) -> bool:
        return self.model in FALLBACK_CAPABLE_MODELS

    @property
    def system_messages_supported(self) -> bool:
        return self.model in SYSTEM_MESSAGE_MODELS


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


def load_settings() -> Settings:
    effort = os.getenv("ADVISOR_EFFORT", "high")
    if effort not in VALID_EFFORTS:
        raise ValueError(f"ADVISOR_EFFORT must be one of {sorted(VALID_EFFORTS)}, got {effort!r}")
    chemical_min = os.getenv("ADVISOR_CHEMICAL_MIN_CONFIDENCE", "high")
    if chemical_min not in ("medium", "high"):
        raise ValueError(f"ADVISOR_CHEMICAL_MIN_CONFIDENCE must be 'medium' or 'high', got {chemical_min!r}")

    return Settings(
        model=os.getenv("ADVISOR_MODEL", "claude-opus-5-5"),
        effort=effort,
        max_turns=_env_int("ADVISOR_MAX_TURNS", 8),
        service_name=os.getenv("ADVISOR_SERVICE_NAME", "Crop Helper"),
        max_image_bytes=_env_int("ADVISOR_MAX_IMAGE_BYTES", 8_000_000),
        max_image_edge=_env_int("ADVISOR_MAX_IMAGE_EDGE", 1568),
        max_images_per_message=_env_int("ADVISOR_MAX_IMAGES_PER_MESSAGE", 3),
        max_photos_per_conversation=_env_int("ADVISOR_MAX_PHOTOS_PER_CONVERSATION", 6),
        chemical_min_confidence=chemical_min,
        db_path=Path(os.getenv("ADVISOR_DB_PATH", str(MVP_DIR / "data" / "advisor.db"))),
        guide_path=Path(os.getenv("ADVISOR_GUIDE_PATH", str(MVP_DIR / "data" / "crop_guide.json"))),
    )
