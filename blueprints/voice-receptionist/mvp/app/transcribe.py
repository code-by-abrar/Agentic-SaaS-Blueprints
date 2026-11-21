"""Speech-to-text for one caller turn, on this machine, with faster-whisper.

    browser clip (.webm / .mp4) -> faster-whisper (voice activity detection skips silence) -> text

The audio never leaves this machine; only the text goes to the Claude API. Each
clip is a few seconds of one person talking, so it is decoded in one go. The
speech model (about 500 MB for "small") downloads on first use into
RECEPTION_WHISPER_CACHE_DIR and is loaded once, then reused.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .config import Settings

logger = logging.getLogger("reception")


class TranscriptionError(Exception):
    """The clip can't be turned into text. The message is shown to the caller's screen."""


@dataclass(frozen=True)
class Heard:
    text: str
    language: str
    seconds: float


class SpeechToText(Protocol):
    def transcribe(self, path: Path, *, language: str | None, max_seconds: float, hint: str) -> Heard: ...


class WhisperSpeechToText:
    """Loads the faster-whisper model on first use. `model_factory` lets tests pass a fake model."""

    def __init__(self, settings: Settings, model_factory: Callable[..., Any] | None = None):
        self.settings = settings
        self._factory = model_factory
        self._model: Any = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                factory = self._factory
                if factory is None:
                    # Imported here: it is a large library, and the app (and its tests)
                    # should start without loading it.
                    from faster_whisper import WhisperModel

                    factory = WhisperModel
                s = self.settings
                s.whisper_cache_dir.mkdir(parents=True, exist_ok=True)
                logger.info("Loading speech model %r (first use may download it)", s.whisper_model)
                self._model = factory(
                    s.whisper_model,
                    device=s.whisper_device,
                    compute_type=s.whisper_compute_type,
                    download_root=str(s.whisper_cache_dir),
                )
            return self._model

    def transcribe(self, path: Path, *, language: str | None, max_seconds: float, hint: str) -> Heard:
        try:
            model = self._load()
        except Exception as exc:  # noqa: BLE001 - download or load failures have many causes
            logger.exception("Could not load the speech model")
            raise TranscriptionError(
                f"Could not load the speech model {self.settings.whisper_model!r}. The first run downloads it, "
                "so check the internet connection and RECEPTION_WHISPER_MODEL. You can type instead meanwhile."
            ) from exc

        try:
            pieces, info = model.transcribe(
                str(path),
                language=language,
                # Greedy decoding: a phone reply has to be fast. Raise to 5 if names come out wrong.
                beam_size=1,
                # Voice activity detection skips silence, the main cause of Whisper
                # "hearing" words that nobody said.
                vad_filter=True,
                condition_on_previous_text=False,
                # Spelling hints: the business name and service names.
                initial_prompt=hint or None,
            )
            seconds = float(info.duration or 0.0)
            if seconds > max_seconds:
                raise TranscriptionError(
                    f"That was {seconds:.0f} seconds; please keep each turn under {max_seconds:.0f} seconds."
                )
            text = " ".join(" ".join(str(p.text).split()) for p in pieces).strip()
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001 - FFmpeg decode errors come in many types
            logger.exception("Transcription failed for %s", path.name)
            raise TranscriptionError("Could not read that recording. Try again, or type instead.") from exc
        if not text:
            raise TranscriptionError("I couldn't hear any speech. Hold the button while you talk.")
        return Heard(text=text, language=str(info.language or ""), seconds=seconds)
