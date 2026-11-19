"""Speech-to-text on this machine with faster-whisper (an open-source Whisper implementation).

    audio file -> faster-whisper (voice activity detection skips silence) -> timed pieces of text
    -> transcript.finalize() -> numbered segments S1, S2, ...

The audio never leaves this machine; only the text transcript goes to the Claude API.
Speech-to-text gives no speaker names, so owners for audio meetings come from the
attendee list (see checks.py).

The speech model (a few hundred MB for "small") downloads on first use into
MEETING_WHISPER_CACHE_DIR and is loaded once, then reused.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .config import Settings
from .transcript import Segment, finalize

logger = logging.getLogger("meetings")

ProgressSink = Callable[[float], None]


class TranscriptionError(Exception):
    """The audio can't be transcribed. The message is shown to the user.

    `retryable` is True when the audio itself is fine (the speech model couldn't
    load), so the audio file is kept for a retry. Otherwise it is deleted.
    """

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class AudioTranscript:
    segments: list[Segment]
    language: str
    duration_seconds: float


class Transcriber(Protocol):
    def transcribe(
        self, path: Path, *, language: str | None, max_seconds: float, on_progress: ProgressSink
    ) -> AudioTranscript: ...


class WhisperTranscriber:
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

    def transcribe(
        self, path: Path, *, language: str | None, max_seconds: float, on_progress: ProgressSink
    ) -> AudioTranscript:
        try:
            model = self._load()
        except Exception as exc:  # noqa: BLE001 - download or load failures have many causes
            logger.exception("Could not load the speech model")
            raise TranscriptionError(
                f"Could not load the speech model {self.settings.whisper_model!r}. The first run downloads it, "
                "so check the internet connection and MEETING_WHISPER_MODEL, then press Retry. "
                "Details are in the server log.",
                retryable=True,
            ) from exc

        try:
            # transcribe() decodes the audio and returns at once; the text is produced
            # lazily while we iterate, so we can check the length before the slow part.
            pieces, info = model.transcribe(
                str(path),
                language=language,
                beam_size=5,
                # Voice activity detection skips silence and music, the main cause of
                # Whisper "hearing" words that nobody said.
                vad_filter=True,
                # Not feeding each piece's text into the next reduces repeated-phrase loops.
                condition_on_previous_text=False,
            )
            duration = float(info.duration or 0.0)
            if duration > max_seconds:
                raise TranscriptionError(
                    f"The recording is {duration / 60:.0f} minutes long; the limit is {max_seconds / 60:.0f} "
                    "minutes (MEETING_MAX_AUDIO_MINUTES)."
                )
            raw: list[Segment] = []
            for piece in pieces:
                text = " ".join(str(piece.text).split())
                if text:
                    raw.append(Segment(id="", start=float(piece.start), end=float(piece.end), speaker="", text=text))
                if duration:
                    on_progress(min(1.0, float(piece.end) / duration))
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001 - FFmpeg decode errors come in many types
            logger.exception("Transcription failed for %s", path.name)
            raise TranscriptionError(
                "Could not read this audio file. Try MP3, M4A or WAV, and check that the file plays."
            ) from exc

        segments = finalize(raw)
        if not segments:
            raise TranscriptionError("No speech was found in the recording.")
        return AudioTranscript(segments=segments, language=str(info.language or ""), duration_seconds=duration)
