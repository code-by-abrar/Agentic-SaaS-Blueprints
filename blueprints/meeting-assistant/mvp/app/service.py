"""The pipeline: upload -> speech-to-text (audio only) -> notes -> checks -> human review -> export.

    create(...)     checks the upload; stores the parsed transcript, or the audio file; queues the job
    _run(id)        background: transcribe the audio if there is no transcript yet (then delete the
                    audio), write the notes with Claude, run the checks, open the meeting for review
    retry(id)       a failed job runs again from where it stopped; a finished transcript is reused
    update_item()   a person accepts, edits or rejects an action item
    add_item()      a person adds an action item the AI missed
    export_markdown the minutes: accepted action items, and the ones still waiting for review

Rules enforced here, in code:
- The audio file is deleted as soon as it is transcribed (unless MEETING_KEEP_AUDIO=true),
  when transcription fails for good, and when the meeting is deleted.
- Action items can only be reviewed once the notes are ready, and the export lists
  only accepted items as action items. Unreviewed ones are clearly marked.
"""

from __future__ import annotations

import logging
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import date
from pathlib import Path
from typing import Any, BinaryIO

from .checks import FLAG_MESSAGES, check_notes, parse_review_date
from .config import AUDIO_EXTENSIONS, MAX_TRANSCRIPT_FILE_BYTES, TRANSCRIPT_EXTENSIONS, Settings
from .db import Database
from .llm import AgentError, describe_api_error
from .notes import MeetingContext, NotesWriter
from .transcribe import Transcriber, TranscriptionError
from .transcript import Segment, TranscriptError, fmt_time, parse_transcript, speakers, total_chars

logger = logging.getLogger("meetings")

ITEM_STATUSES = ("needs_review", "accepted", "rejected")
MAX_TASK_CHARS = 500
MAX_OWNER_CHARS = 80
COPY_CHUNK = 1024 * 1024


class InlineExecutor(Executor):
    """Runs submitted work immediately in the calling thread. Used by the tests."""

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        fn(*args, **kwargs)
        return None


class DaemonExecutor(Executor):
    """Runs each submitted job on its own daemon thread, at most `max_workers` at a time.

    Daemon threads don't keep the process alive, so stopping or reloading the
    server never waits for a long transcription. A job cut off this way is
    marked failed the next time the server starts, and can be retried.
    """

    def __init__(self, max_workers: int):
        self._slots = threading.BoundedSemaphore(max_workers)

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        def run() -> None:
            with self._slots:
                fn(*args, **kwargs)

        threading.Thread(target=run, daemon=True, name="meeting-job").start()
        return None


def source_kind(filename: str) -> str:
    extension = Path(filename).suffix.lower()
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in TRANSCRIPT_EXTENSIONS:
        return "transcript"
    allowed = ", ".join(sorted(AUDIO_EXTENSIONS | TRANSCRIPT_EXTENSIONS))
    raise AgentError("unsupported_type", f"Unsupported file type. Upload one of: {allowed}.", 415)


def merge_people(*groups: list[str]) -> list[str]:
    """Names from several lists, without duplicates (ignoring case), in order."""
    seen: dict[str, str] = {}
    for group in groups:
        for name in group:
            seen.setdefault(name.casefold(), name)
    return list(seen.values())


def md(text: str) -> str:
    """Escape Markdown so transcript text can't add links, images or table columns to the export."""
    out = " ".join(str(text).split())
    for ch in "\\`*_[]<>|#!":
        out = out.replace(ch, "\\" + ch)
    return out


class MeetingService:
    def __init__(
        self,
        client_factory: Callable[[], Any],
        settings: Settings,
        db: Database,
        transcriber: Transcriber,
        *,
        executor: Executor | None = None,
    ):
        self.settings = settings
        self.db = db
        self.transcriber = transcriber
        self._client_factory = client_factory
        self._writer: NotesWriter | None = None
        # One job at a time: speech-to-text uses every CPU core it can get.
        self.executor = executor or DaemonExecutor(max_workers=1)

    def writer(self) -> NotesWriter:
        # The Claude client is created on first use, so uploads and transcription
        # work before an API key is set; the key is only needed for the notes step.
        if self._writer is None:
            self._writer = NotesWriter(self._client_factory(), self.settings)
        return self._writer

    # ---------- step 1: upload ----------

    def create(
        self,
        *,
        filename: str,
        source: BinaryIO,
        title: str,
        meeting_date: date | None,
        attendees: list[str],
        language: str,
        notes_language: str,
    ) -> str:
        kind = source_kind(filename)
        segments: list[Segment] = []
        if kind == "transcript":
            # Parse before creating anything, so a bad file leaves no trace.
            raw = source.read(MAX_TRANSCRIPT_FILE_BYTES + 1)
            if len(raw) > MAX_TRANSCRIPT_FILE_BYTES:
                raise AgentError("too_large", f"Transcript files can be at most {MAX_TRANSCRIPT_FILE_BYTES // 1_000_000} MB.", 413)
            try:
                segments = parse_transcript(filename, raw)
            except TranscriptError as exc:
                raise AgentError("bad_transcript", str(exc), 422) from None
            self._check_length(segments, status=422)

        meeting_id = self.db.create_meeting(
            title=title,
            meeting_date=meeting_date.isoformat() if meeting_date else None,
            attendees=attendees,
            source_kind=kind,
            source_name=Path(filename).name[:200],
            language="" if language == "auto" else language,
            notes_language=notes_language,
        )
        if kind == "transcript":
            self.db.save_transcript(meeting_id, segments)
        else:
            try:
                self._store_audio(meeting_id, filename, source)
            except BaseException:
                self.delete(meeting_id)
                raise
        self.executor.submit(self._run_safely, meeting_id)
        return meeting_id

    def _store_audio(self, meeting_id: str, filename: str, source: BinaryIO) -> None:
        self.settings.upload_dir.mkdir(parents=True, exist_ok=True)
        # Our own file name: never trust the uploaded name as a path.
        path = self.settings.upload_dir / f"{meeting_id}{Path(filename).suffix.lower()}"
        self.db.set_audio_path(meeting_id, path)
        written = 0
        with path.open("wb") as out:
            while chunk := source.read(COPY_CHUNK):
                written += len(chunk)
                if written > self.settings.max_upload_bytes:
                    raise AgentError(
                        "too_large", f"The file is larger than {self.settings.max_upload_mb} MB (MEETING_MAX_UPLOAD_MB).", 413
                    )
                out.write(chunk)
        if written == 0:
            raise AgentError("empty_file", "The uploaded file is empty.", 422)

    def _check_length(self, segments: list[Segment], status: int) -> None:
        chars = total_chars(segments)
        if chars > self.settings.max_transcript_chars:
            raise AgentError(
                "too_long",
                f"The transcript has {chars:,} characters; the limit is {self.settings.max_transcript_chars:,} "
                "(MEETING_MAX_TRANSCRIPT_CHARS).",
                status,
            )

    # ---------- step 2: background job ----------

    def _run_safely(self, meeting_id: str) -> None:
        try:
            self._run(meeting_id)
        except AgentError as exc:
            if exc.usage is not None:
                self.db.add_usage(meeting_id, exc.usage.to_dict())
            self.db.set_status(meeting_id, "failed", error=exc.message)
        except Exception as exc:  # noqa: BLE001 - a background job must always end in a final state
            described = describe_api_error(exc)
            if described is None:
                logger.exception("Meeting job %s crashed", meeting_id)
            self.db.set_status(meeting_id, "failed", error=described[1] if described else "Unexpected error. See the server log.")

    def _run(self, meeting_id: str) -> None:
        meeting = self.db.get_meeting(meeting_id)
        if meeting is None:
            return
        segments = self.db.get_segments(meeting_id)
        if not segments:
            segments = self._transcribe(meeting_id, meeting)
        self._check_length(segments, status=422)

        self.db.set_status(meeting_id, "summarizing")
        meeting_date = date.fromisoformat(meeting["meeting_date"]) if meeting["meeting_date"] else None
        context = MeetingContext(
            title=meeting["title"],
            meeting_date=meeting_date,
            attendees=meeting["attendees"],
            notes_language=meeting["notes_language"],
        )
        raw, usage = self.writer().write(segments, context)
        self.db.add_usage(meeting_id, usage.to_dict())

        checked = check_notes(
            raw,
            segments,
            known_people=merge_people(meeting["attendees"], speakers(segments)),
            meeting_date=meeting_date,
            max_action_items=self.settings.max_action_items,
            fallback_title=meeting["title"] or Path(meeting["source_name"]).stem,
        )
        self.db.save_notes(meeting_id, checked.summary_dict(), checked.action_items, checked.warnings)

    def _transcribe(self, meeting_id: str, meeting: dict[str, Any]) -> list[Segment]:
        audio = self.db.audio_path(meeting_id)
        if audio is None or not audio.exists():
            raise AgentError("no_audio", "The audio file is gone, so it can't be transcribed. Upload it again.", 409)
        self.db.set_status(meeting_id, "transcribing")
        last = [0.0]

        def on_progress(progress: float) -> None:
            if progress - last[0] >= 0.01 or progress >= 1.0:  # don't write to the database for every piece
                last[0] = progress
                self.db.set_progress(meeting_id, progress)

        try:
            result = self.transcriber.transcribe(
                audio,
                language=meeting["language"] or None,
                max_seconds=self.settings.max_audio_minutes * 60,
                on_progress=on_progress,
            )
        except TranscriptionError as exc:
            if not exc.retryable:
                self._delete_audio(meeting_id)  # a retry wouldn't help; don't keep the recording
            raise AgentError("transcription_failed", str(exc), 422) from None

        self.db.save_transcript(meeting_id, result.segments, language=result.language, duration=result.duration_seconds)
        if not self.settings.keep_audio:
            self._delete_audio(meeting_id)
        return result.segments

    def _delete_audio(self, meeting_id: str) -> None:
        path = self.db.audio_path(meeting_id)
        if path is not None:
            path.unlink(missing_ok=True)
            self.db.set_audio_path(meeting_id, None)

    def retry(self, meeting_id: str) -> None:
        meeting = self.db.get_meeting(meeting_id)
        if meeting is None:
            raise AgentError("not_found", "Unknown meeting", 404)
        if meeting["status"] != "failed":
            raise AgentError("not_failed", "Only a failed meeting can be retried.", 409)
        if not self.db.get_segments(meeting_id) and not meeting["has_audio"]:
            raise AgentError("nothing_to_retry", "The recording was deleted, so there is nothing to retry. Upload it again.", 409)
        if not self.db.requeue_failed(meeting_id):
            raise AgentError("not_failed", "Only a failed meeting can be retried.", 409)
        self.executor.submit(self._run_safely, meeting_id)

    # ---------- step 3: review ----------

    def _reviewable(self, meeting_id: str) -> dict[str, Any]:
        meeting = self.db.get_meeting(meeting_id)
        if meeting is None:
            raise AgentError("not_found", "Unknown meeting", 404)
        if meeting["status"] != "review":
            raise AgentError("not_ready", "Action items can be reviewed once the notes are ready.", 409)
        return meeting

    @staticmethod
    def _clean_fields(task: str | None, owner: str | None, due_date: str | None) -> dict[str, str]:
        fields: dict[str, str] = {}
        if task is not None:
            task = " ".join(task.split())
            if not task or len(task) > MAX_TASK_CHARS:
                raise AgentError("invalid_item", f"The task needs 1 to {MAX_TASK_CHARS} characters.", 422)
            fields["task"] = task
        if owner is not None:
            owner = " ".join(owner.split())
            if len(owner) > MAX_OWNER_CHARS:
                raise AgentError("invalid_item", f"The owner can be at most {MAX_OWNER_CHARS} characters.", 422)
            fields["owner"] = owner  # the reviewer decides; any name is allowed here
        if due_date is not None:
            try:
                fields["due_date"] = parse_review_date(due_date)
            except ValueError:
                raise AgentError("invalid_item", "Due date must be a real date in YYYY-MM-DD format.", 422) from None
        return fields

    def update_item(self, meeting_id: str, item_id: int, changes: dict[str, Any]) -> dict[str, Any]:
        self._reviewable(meeting_id)
        if self.db.get_item(meeting_id, item_id) is None:
            raise AgentError("not_found", "Unknown action item", 404)
        fields: dict[str, Any] = self._clean_fields(changes.get("task"), changes.get("owner"), changes.get("due_date"))
        status = changes.get("status")
        if status is not None:
            if status not in ITEM_STATUSES:
                raise AgentError("invalid_item", f"status must be one of {list(ITEM_STATUSES)}", 422)
            fields["status"] = status
        self.db.update_item(meeting_id, item_id, fields)
        return self._item_view(self.db.get_item(meeting_id, item_id))  # type: ignore[arg-type]

    def add_item(self, meeting_id: str, task: str, owner: str, due_date: str) -> dict[str, Any]:
        self._reviewable(meeting_id)
        fields = self._clean_fields(task, owner, due_date)
        item_id = self.db.add_item(meeting_id, fields["task"], fields["owner"], fields["due_date"])
        return self._item_view(self.db.get_item(meeting_id, item_id))  # type: ignore[arg-type]

    # ---------- reading ----------

    @staticmethod
    def _item_view(item: dict[str, Any]) -> dict[str, Any]:
        return {**item, "flag_messages": [FLAG_MESSAGES.get(f, f) for f in item["flags"]]}

    def detail(self, meeting_id: str) -> dict[str, Any] | None:
        meeting = self.db.get_meeting(meeting_id)
        if meeting is None:
            return None
        notes = meeting["notes"]
        if notes:
            for decision in notes["decisions"]:
                decision["flag_messages"] = [FLAG_MESSAGES.get(f, f) for f in decision["flags"]]
        items = [self._item_view(i) for i in self.db.list_items(meeting_id)]
        meeting["action_items"] = items
        meeting["segments"] = [s.to_dict() for s in self.db.get_segments(meeting_id)]
        meeting["review"] = {status: sum(1 for i in items if i["status"] == status) for status in ITEM_STATUSES}
        return meeting

    def delete(self, meeting_id: str) -> bool:
        self._delete_audio(meeting_id)
        return self.db.delete_meeting(meeting_id)

    # ---------- step 4: export ----------

    def export_markdown(self, meeting_id: str) -> str:
        meeting = self.detail(meeting_id)
        if meeting is None:
            raise AgentError("not_found", "Unknown meeting", 404)
        notes = meeting["notes"]
        if meeting["status"] != "review" or not notes:
            raise AgentError("not_ready", "The notes aren't ready yet.", 409)
        by_id = {s["id"]: s for s in meeting["segments"]}

        def where(ids: list[str]) -> str:
            refs = []
            for sid in ids:
                start = by_id.get(sid, {}).get("start")
                refs.append(f"{sid} {fmt_time(start)}".strip())
            return ", ".join(refs)

        lines = [f"# {md(notes['title'])}", ""]
        facts = []
        if meeting["meeting_date"]:
            facts.append(f"**Date:** {meeting['meeting_date']}")
        if meeting["attendees"]:
            facts.append("**Attendees:** " + ", ".join(md(a) for a in meeting["attendees"]))
        facts.append(f"**Source:** {md(meeting['source_name'])}")
        lines += [" · ".join(facts), ""]
        lines += [
            "> Draft notes written by AI from the meeting transcript, then reviewed by a person. "
            "Segment numbers (S12) point to the transcript.",
            "",
            "## Summary",
            "",
            md(notes["summary"]),
            "",
        ]

        if notes["decisions"]:
            lines += ["## Decisions", ""]
            for d in notes["decisions"]:
                mark = "" if d["quote_checked"] else " (quote not found in the transcript: check it)"
                lines.append(f"- {md(d['decision'])} ({where(d['segments']) or 'no source'}){mark}")
            lines.append("")

        accepted = [i for i in meeting["action_items"] if i["status"] == "accepted"]
        pending = [i for i in meeting["action_items"] if i["status"] == "needs_review"]
        lines += ["## Action items", ""]
        if accepted:
            lines += ["| Task | Owner | Due | Source |", "|---|---|---|---|"]
            for i in accepted:
                due = i["due_date"] or ""
                if i["due_text"]:
                    due = f"{due} ({md(i['due_text'])})".strip()
                source = "added by reviewer" if i["source"] == "reviewer" else where(i["segments"])
                lines.append(f"| {md(i['task'])} | {md(i['owner']) or 'Unassigned'} | {due or '-'} | {source or '-'} |")
        else:
            lines.append("No accepted action items yet.")
        lines.append("")

        if pending:
            lines += ["## Not yet reviewed", "", "These were suggested by the AI and nobody has checked them yet.", ""]
            for i in pending:
                owner = f" (suggested owner: {md(i['owner'])})" if i["owner"] else ""
                lines.append(f"- {md(i['task'])}{owner}")
            lines.append("")

        if notes["open_questions"]:
            lines += ["## Open questions", ""]
            lines += [f"- {md(q['question'])}" for q in notes["open_questions"]]
            lines.append("")

        if notes["topics"]:
            lines += ["## Discussion", ""]
            for t in notes["topics"]:
                ref = f" ({where(t['segments'])})" if t["segments"] else ""
                lines += [f"### {md(t['title'])}", "", md(t["summary"]) + ref, ""]

        return "\n".join(lines).rstrip() + "\n"
