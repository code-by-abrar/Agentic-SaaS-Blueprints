"""Transcripts: parse WebVTT, SRT and plain-text files into numbered segments, and render them for the model.

A segment is one stretch of speech: an ID ("S12"), the start and end time when
known, the speaker when known, and the words. Decisions and action items point
back to segment IDs, so a person can check each one against the transcript in
one click, and code can check their quotes (see checks.py).

Where segments come from:
- Transcript files from meeting tools. Teams writes WebVTT with <v Name> voice
  tags; Zoom writes WebVTT or SRT with "Name: words" lines. Both carry speaker names.
- Audio, transcribed on this machine by transcribe.py. Speech-to-text gives
  times and words but no speaker names.
"""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, replace
from pathlib import PurePath
from typing import Any

# Consecutive pieces from the same speaker are joined into one segment up to this
# size. Meeting tools often write one cue per few words; fewer, fuller segments
# make the prompt shorter and the citations easier to read.
MERGE_MAX_CHARS = 400
MERGE_MAX_GAP_SECONDS = 3.0
MAX_SPEAKER_CHARS = 40
MAX_SPEAKER_WORDS = 4


class TranscriptError(ValueError):
    """A transcript file we can't use. The message is shown to the user."""


@dataclass(frozen=True)
class Segment:
    id: str  # "S1", "S2", ... in transcript order
    start: float | None  # seconds from the start of the meeting
    end: float | None
    speaker: str  # "" when unknown
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_TIME = r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?"
_CUE_TIME_RE = re.compile(rf"^\s*({_TIME})\s*-->\s*({_TIME})")
_VOICE_RE = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]+)>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")
_SPEAKER_PREFIX_RE = re.compile(r"^([^\s:][^:]{0,60}?):\s+(.+)$")
# Plain-text timestamps: "[00:01:02]" or "[1:02]" anywhere, or a bare "00:01:02" (with hours) at the start.
_PLAIN_TIME_RE = re.compile(rf"^\s*(?:\[({_TIME})\]|(\d{{1,2}}:\d{{2}}:\d{{2}}))\s*[-–]?\s*(.*)$")
_CLOSING_TAG_RE = re.compile(r"<(/?\s*transcript)", re.IGNORECASE)


# ---------- reading files ----------

def decode_text(raw: bytes) -> str:
    """UTF-8 (with or without a byte order mark) or UTF-16 with a byte order mark."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            raise TranscriptError("The transcript file isn't valid UTF-16 text.") from None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise TranscriptError("Save the transcript as UTF-8 text and upload it again.") from None


def parse_time(value: str) -> float:
    """'01:02:03.500', '02:03,5' or '2:03' -> seconds."""
    value = value.replace(",", ".")
    parts = value.split(":")
    seconds = float(parts[-1])
    minutes = int(parts[-2])
    hours = int(parts[-3]) if len(parts) == 3 else 0
    return hours * 3600 + minutes * 60 + seconds


def _blocks(lines: list[str]) -> list[list[str]]:
    """Split lines into blocks separated by blank lines."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line.rstrip())
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", text)).split())


def split_speaker(text: str) -> tuple[str, str]:
    """'Sara Malik: We ship Friday' -> ('Sara Malik', 'We ship Friday'). ('', text) if there is no name prefix.

    A prefix counts as a name only if it is short and looks like one (at most four
    words, no sentence punctuation), so "Note: ..." style lines may still slip
    through; that only affects speaker labels, never the words.
    """
    match = _SPEAKER_PREFIX_RE.match(text)
    if not match:
        return "", text
    name, rest = match.group(1).strip(), match.group(2).strip()
    if (
        len(name) > MAX_SPEAKER_CHARS
        or len(name.split()) > MAX_SPEAKER_WORDS
        or any(ch in name for ch in ".?!,;\"()[]")
        or name.lower().startswith(("http", "www"))
    ):
        return "", text
    return name, rest


def _cue(text_lines: list[str], start: float | None, end: float | None) -> Segment | None:
    joined = " ".join(text_lines)
    voice = _VOICE_RE.search(joined)
    speaker = _clean(voice.group(1)) if voice else ""
    words = _clean(joined)
    if not speaker:
        speaker, words = split_speaker(words)
    if not words:
        return None
    return Segment(id="", start=start, end=end, speaker=speaker[:MAX_SPEAKER_CHARS], text=words)


def parse_vtt(text: str) -> list[Segment]:
    lines = text.splitlines()
    if not lines or not lines[0].lstrip("﻿").startswith("WEBVTT"):
        raise TranscriptError("This isn't a WebVTT file: the first line must be WEBVTT.")
    segments: list[Segment] = []
    for block in _blocks(lines[1:]):
        if block[0].startswith(("NOTE", "STYLE", "REGION")):
            continue
        index = next((i for i, line in enumerate(block) if "-->" in line), None)
        if index is None:
            continue
        match = _CUE_TIME_RE.match(block[index])
        if not match:
            continue
        cue = _cue(block[index + 1:], parse_time(match.group(1)), parse_time(match.group(2)))
        if cue:
            segments.append(cue)
    return segments


def parse_srt(text: str) -> list[Segment]:
    segments: list[Segment] = []
    for block in _blocks(text.splitlines()):
        index = next((i for i, line in enumerate(block) if "-->" in line), None)
        if index is None:
            continue
        match = _CUE_TIME_RE.match(block[index])
        if not match:
            continue
        cue = _cue(block[index + 1:], parse_time(match.group(1)), parse_time(match.group(2)))
        if cue:
            segments.append(cue)
    return segments


def parse_plain(text: str) -> list[Segment]:
    """One segment per line: optional "[00:01:02]" timestamp, optional "Name:" prefix, then the words."""
    segments: list[Segment] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        start = None
        match = _PLAIN_TIME_RE.match(line)
        if match:
            start = parse_time(match.group(1) or match.group(2))
            line = match.group(3).strip()
        speaker, words = split_speaker(_clean(line))
        if words:
            segments.append(Segment(id="", start=start, end=None, speaker=speaker, text=words))
    return segments


# ---------- shaping segments ----------

def merge_segments(segments: list[Segment]) -> list[Segment]:
    """Join consecutive pieces from the same speaker into fuller segments."""
    merged: list[Segment] = []
    for seg in segments:
        if merged:
            last = merged[-1]
            same_speaker = last.speaker == seg.speaker
            known_times = last.end is not None and seg.start is not None
            close = not known_times or seg.start - last.end <= MERGE_MAX_GAP_SECONDS  # type: ignore[operator]
            # Without speaker names, only join pieces whose timing shows they belong together.
            identifiable = bool(seg.speaker) or known_times
            if same_speaker and identifiable and close and len(last.text) + len(seg.text) < MERGE_MAX_CHARS:
                merged[-1] = replace(last, end=seg.end if seg.end is not None else last.end,
                                     text=f"{last.text} {seg.text}")
                continue
        merged.append(seg)
    return merged


def number_segments(segments: list[Segment]) -> list[Segment]:
    return [replace(seg, id=f"S{i}") for i, seg in enumerate(segments, 1)]


def finalize(segments: list[Segment]) -> list[Segment]:
    """Merge, then number. Used for transcript files and for speech-to-text output."""
    return number_segments(merge_segments(segments))


def parse_transcript(filename: str, raw: bytes) -> list[Segment]:
    text = decode_text(raw)
    extension = PurePath(filename).suffix.lower()
    if extension == ".vtt" or text.lstrip("﻿").startswith("WEBVTT"):
        segments = parse_vtt(text)
    elif extension == ".srt":
        segments = parse_srt(text)
    else:
        segments = parse_plain(text)
    segments = finalize(segments)
    if not segments:
        raise TranscriptError("No speech found in the transcript file.")
    return segments


# ---------- reading segments ----------

def fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = int(seconds)
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def speakers(segments: list[Segment]) -> list[str]:
    """Speaker names in order of first appearance."""
    return list(dict.fromkeys(seg.speaker for seg in segments if seg.speaker))


def total_chars(segments: list[Segment]) -> int:
    return sum(len(seg.text) for seg in segments)


def render_for_prompt(segments: list[Segment]) -> str:
    """'[S12 00:14:05] Sara: words' lines. A literal </transcript> in speech can't close our tag."""
    lines = []
    for seg in segments:
        label = seg.id if seg.start is None else f"{seg.id} {fmt_time(seg.start)}"
        who = f"{seg.speaker}: " if seg.speaker else ""
        text = _CLOSING_TAG_RE.sub(lambda m: "‹" + m.group(1), seg.text)
        lines.append(f"[{label}] {who}{text}")
    return "\n".join(lines)
