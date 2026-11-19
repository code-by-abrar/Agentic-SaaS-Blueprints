from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.transcribe import TranscriptionError, WhisperTranscriber


def piece(start: float, end: float, text: str) -> SimpleNamespace:
    return SimpleNamespace(start=start, end=end, text=text)


class FakeWhisperModel:
    """Behaves like faster_whisper.WhisperModel: transcribe() returns (lazy pieces, info)."""

    instances: list["FakeWhisperModel"] = []

    def __init__(self, name: str, **kwargs: Any):
        self.name = name
        self.kwargs = kwargs
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.pieces: list[SimpleNamespace] = []
        self.duration = 60.0
        self.error: Exception | None = None
        self.consumed = False
        FakeWhisperModel.instances.append(self)

    def transcribe(self, path: str, **kwargs: Any):
        self.calls.append((path, kwargs))
        if self.error:
            raise self.error

        def lazy():
            self.consumed = True
            yield from self.pieces

        return lazy(), SimpleNamespace(duration=self.duration, language="ur")


@pytest.fixture
def whisper(settings):
    FakeWhisperModel.instances = []
    return WhisperTranscriber(settings, model_factory=FakeWhisperModel)


def run(transcriber, language=None, max_seconds=7200.0):
    progress: list[float] = []
    result = transcriber.transcribe(Path("meeting.m4a"), language=language, max_seconds=max_seconds,
                                    on_progress=progress.append)
    return result, progress


def test_pieces_become_numbered_segments_without_speakers(whisper) -> None:
    assert not whisper.loaded
    whisper._load().pieces = [
        piece(0.0, 4.0, " Assalam o alaikum, shuru karte hain. "),
        piece(4.5, 8.0, " "),  # empty pieces are skipped
        piece(30.0, 36.0, "Main kal tak report bhej dungi."),
    ]
    result, progress = run(whisper)
    assert [(s.id, s.start, s.speaker, s.text) for s in result.segments] == [
        ("S1", 0.0, "", "Assalam o alaikum, shuru karte hain."),
        ("S2", 30.0, "", "Main kal tak report bhej dungi."),
    ]
    assert result.language == "ur" and result.duration_seconds == 60.0
    assert progress == [pytest.approx(4 / 60), pytest.approx(8 / 60), pytest.approx(36 / 60)]


def test_model_settings_and_transcribe_options(whisper, settings) -> None:
    whisper._load().pieces = [piece(0.0, 2.0, "Hello everyone, let's start.")]
    run(whisper, language="ur")
    run(whisper)
    [model] = FakeWhisperModel.instances  # loaded once, then reused
    assert model.name == "tiny"
    assert model.kwargs == {"device": "cpu", "compute_type": "int8", "download_root": str(settings.whisper_cache_dir)}
    assert settings.whisper_cache_dir.is_dir()
    (_, first), (_, second) = model.calls
    assert first["language"] == "ur" and second["language"] is None
    assert first["vad_filter"] is True and first["condition_on_previous_text"] is False


def test_too_long_recording_stops_before_the_slow_part(whisper) -> None:
    model = whisper._load()
    model.duration = 3 * 3600
    model.pieces = [piece(0.0, 2.0, "Hello")]
    with pytest.raises(TranscriptionError, match="180 minutes long; the limit is 120") as caught:
        run(whisper)
    assert not model.consumed
    assert caught.value.retryable is False


def test_unreadable_audio_is_a_permanent_error(whisper) -> None:
    whisper._load().error = ValueError("Invalid data found when processing input")
    with pytest.raises(TranscriptionError, match="Could not read this audio file") as caught:
        run(whisper)
    assert caught.value.retryable is False


def test_silence_is_reported(whisper) -> None:
    whisper._load().pieces = []
    with pytest.raises(TranscriptionError, match="No speech"):
        run(whisper)


def test_model_load_failure_is_retryable(settings) -> None:
    def broken(*args: Any, **kwargs: Any):
        raise OSError("connection refused while downloading")

    transcriber = WhisperTranscriber(settings, model_factory=broken)
    with pytest.raises(TranscriptionError, match="Could not load the speech model") as caught:
        run(transcriber)
    assert caught.value.retryable is True
    assert not transcriber.loaded
