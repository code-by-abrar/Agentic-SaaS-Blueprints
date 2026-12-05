"""WhisperSpeechToText with a fake faster-whisper model: no download, no audio decoding."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.transcribe import TranscriptionError, WhisperSpeechToText


class FakeModel:
    def __init__(self, texts, duration=3.0, language="ur", error=None):
        self.texts, self.duration, self.language, self.error = texts, duration, language, error
        self.calls = []

    def transcribe(self, path, **kwargs):
        self.calls.append({"path": path, **kwargs})
        if self.error:
            raise self.error
        pieces = (SimpleNamespace(text=t) for t in self.texts)
        return pieces, SimpleNamespace(duration=self.duration, language=self.language)


def make(settings, model=None, factory_error=None):
    created = []

    def factory(name, **kwargs):
        if factory_error:
            raise factory_error
        created.append({"name": name, **kwargs})
        return model

    return WhisperSpeechToText(settings, model_factory=factory), created


def test_loads_once_and_passes_fast_settings(settings, tmp_path: Path) -> None:
    model = FakeModel([" Tomorrow morning ", " oil   change "])
    stt, created = make(settings, model)
    assert not stt.loaded
    heard = stt.transcribe(tmp_path / "a.webm", language="ur", max_seconds=30, hint="Raftaar Auto Care.")
    stt.transcribe(tmp_path / "b.webm", language=None, max_seconds=30, hint="")
    assert stt.loaded and len(created) == 1
    assert created[0]["name"] == "tiny" and created[0]["download_root"] == str(settings.whisper_cache_dir)
    assert (heard.text, heard.language, heard.seconds) == ("Tomorrow morning oil change", "ur", 3.0)
    first, second = model.calls
    assert first["beam_size"] == 1 and first["vad_filter"] is True
    assert first["initial_prompt"] == "Raftaar Auto Care." and first["language"] == "ur"
    assert second["initial_prompt"] is None and second["language"] is None


def test_too_long_clip(settings, tmp_path: Path) -> None:
    stt, _ = make(settings, FakeModel(["hello"], duration=45))
    with pytest.raises(TranscriptionError, match="under 30 seconds"):
        stt.transcribe(tmp_path / "a.webm", language=None, max_seconds=30, hint="")


def test_silence(settings, tmp_path: Path) -> None:
    stt, _ = make(settings, FakeModel(["  ", ""]))
    with pytest.raises(TranscriptionError, match="couldn't hear any speech"):
        stt.transcribe(tmp_path / "a.webm", language=None, max_seconds=30, hint="")


def test_undecodable_audio(settings, tmp_path: Path) -> None:
    stt, _ = make(settings, FakeModel([], error=ValueError("Invalid data found when processing input")))
    with pytest.raises(TranscriptionError, match="Could not read that recording"):
        stt.transcribe(tmp_path / "a.webm", language=None, max_seconds=30, hint="")


def test_model_download_failure_says_typing_still_works(settings, tmp_path: Path) -> None:
    stt, _ = make(settings, factory_error=OSError("offline"))
    with pytest.raises(TranscriptionError, match="You can type instead"):
        stt.transcribe(tmp_path / "a.webm", language=None, max_seconds=30, hint="")
    assert not stt.loaded
