import io
from datetime import date

import anthropic
import httpx2
import pytest

from app.llm import AgentError
from app.transcribe import TranscriptionError
from tests.fakes import MEETING_DATE, audio_result, good_notes, item, message, notes_message


def upload_audio(service, data: bytes = b"fake-audio-bytes", filename: str = "call.m4a", **fields):
    values = {"title": "Call", "meeting_date": date.fromisoformat(MEETING_DATE), "attendees": [],
              "language": "auto", "notes_language": "en"}
    values.update(fields)
    return service.create(filename=filename, source=io.BytesIO(data), **values)


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))


# ---------- the pipeline ----------

def test_transcript_upload_runs_to_review(make_service, upload_transcript) -> None:
    service, client, transcriber = make_service([notes_message()])
    meeting_id = upload_transcript(service, title="Weekly sync")

    meeting = service.detail(meeting_id)
    assert meeting["status"] == "review" and meeting["error"] is None
    assert meeting["source_kind"] == "transcript" and transcriber.calls == []
    assert [s["id"] for s in meeting["segments"]] == ["S1", "S2", "S3"]
    [action] = meeting["action_items"]
    assert (action["task"], action["owner"], action["due_date"], action["status"]) == (
        "Fix the checkout bug", "Bilal Raza", "2026-11-26", "needs_review")
    assert action["quote_checked"] is True and action["flag_messages"] == []
    assert meeting["notes"]["decisions"][0]["quote_checked"] is True
    assert meeting["review"] == {"needs_review": 1, "accepted": 0, "rejected": 0}
    assert meeting["usage"]["model_calls"] == 1 and meeting["usage"]["cost_usd"] == pytest.approx(0.044)
    assert "Meeting title from the user: Weekly sync" in client.requests[0]["messages"][0]["content"]


def test_audio_is_transcribed_then_deleted(make_service, settings) -> None:
    service, client, transcriber = make_service([notes_message()], [audio_result(language="en", duration=95.0)])
    meeting_id = upload_audio(service, attendees=["Bilal Raza"])

    [call] = transcriber.calls
    assert call["exists"] and call["language"] is None and call["max_seconds"] == 7200
    assert call["path"].name == f"{meeting_id}.m4a"  # our own file name, not the uploaded one
    meeting = service.detail(meeting_id)
    assert meeting["status"] == "review"
    assert (meeting["language"], meeting["duration_seconds"], meeting["progress"]) == ("en", 95.0, 1.0)
    assert meeting["has_audio"] is False
    assert list(settings.upload_dir.iterdir()) == []
    # No speaker names in audio: the owner comes from the attendee list.
    assert meeting["action_items"][0]["owner"] == "Bilal Raza"


def test_audio_can_be_kept_on_request(make_service, settings) -> None:
    service, _, _ = make_service([notes_message()], [audio_result()], keep_audio=True)
    meeting_id = upload_audio(service)
    assert service.detail(meeting_id)["has_audio"] is True
    assert (settings.upload_dir / f"{meeting_id}.m4a").read_bytes() == b"fake-audio-bytes"


def test_requested_language_is_passed_to_speech_to_text(make_service) -> None:
    service, _, transcriber = make_service([notes_message()], [audio_result()])
    upload_audio(service, language="ur")
    assert transcriber.calls[0]["language"] == "ur"


def test_owner_not_among_attendees_is_cleared_for_audio(make_service) -> None:
    notes = good_notes(action_items=[item(owner="Kamran")])
    service, _, _ = make_service([notes_message(notes)], [audio_result()])
    meeting_id = upload_audio(service, attendees=["Bilal Raza", "Sara Malik"])
    [action] = service.detail(meeting_id)["action_items"]
    assert action["owner"] == "" and action["flags"] == ["owner_unknown"]
    assert action["ai_proposal"]["owner"] == "Kamran"


# ---------- failures and retries ----------

def test_unreadable_audio_fails_and_the_recording_is_deleted(make_service, settings) -> None:
    service, _, _ = make_service([], [TranscriptionError("Could not read this audio file.")])
    meeting_id = upload_audio(service)
    meeting = service.detail(meeting_id)
    assert (meeting["status"], meeting["error"]) == ("failed", "Could not read this audio file.")
    assert meeting["has_audio"] is False and list(settings.upload_dir.iterdir()) == []
    with pytest.raises(AgentError) as caught:
        service.retry(meeting_id)
    assert (caught.value.status, caught.value.code) == (409, "nothing_to_retry")


def test_speech_model_failure_keeps_the_audio_for_a_retry(make_service) -> None:
    service, _, transcriber = make_service(
        [notes_message()], [TranscriptionError("Could not load the speech model.", retryable=True), audio_result()]
    )
    meeting_id = upload_audio(service)
    assert service.detail(meeting_id)["status"] == "failed"
    assert service.detail(meeting_id)["has_audio"] is True

    service.retry(meeting_id)
    assert service.detail(meeting_id)["status"] == "review"
    assert len(transcriber.calls) == 2


def test_notes_failure_is_retried_without_transcribing_again(make_service) -> None:
    service, client, transcriber = make_service([connection_error(), notes_message()], [audio_result()])
    meeting_id = upload_audio(service)
    meeting = service.detail(meeting_id)
    assert (meeting["status"], meeting["error"]) == ("failed", "Could not reach the Claude API. Please try again.")
    assert len(meeting["segments"]) == 2  # the transcript survived

    service.retry(meeting_id)
    assert service.detail(meeting_id)["status"] == "review"
    assert len(transcriber.calls) == 1 and len(client.requests) == 2


def test_missing_api_key_gives_a_clear_message(make_service, upload_transcript) -> None:
    error = TypeError('"Could not resolve authentication method. Expected either api_key or auth_token to be set."')
    service, _, _ = make_service([error])
    meeting = service.detail(upload_transcript(service))
    assert meeting["error"] == "No Claude API key found. Set ANTHROPIC_API_KEY in .env."


def test_refusal_fails_but_its_cost_is_recorded(make_service, upload_transcript) -> None:
    service, _, _ = make_service([message([], "refusal")])
    meeting = service.detail(upload_transcript(service))
    assert (meeting["status"], meeting["error"]) == ("failed", "Claude declined to write notes for this transcript.")
    assert meeting["usage"]["model_calls"] == 1


def test_only_failed_meetings_can_be_retried(make_service, upload_transcript) -> None:
    service, _, _ = make_service([notes_message()])
    meeting_id = upload_transcript(service)
    with pytest.raises(AgentError) as caught:
        service.retry(meeting_id)
    assert caught.value.status == 409
    with pytest.raises(AgentError) as caught:
        service.retry("mtg_missing")
    assert caught.value.status == 404


# ---------- upload checks ----------

def test_unsupported_file_types_are_refused_before_anything_is_stored(make_service, db) -> None:
    service, _, _ = make_service()
    with pytest.raises(AgentError) as caught:
        upload_audio(service, filename="minutes.docx")
    assert caught.value.status == 415
    assert db.list_meetings() == []


def test_bad_or_long_transcripts_are_refused_before_anything_is_stored(make_service, upload_transcript, db) -> None:
    service, _, _ = make_service(max_transcript_chars=50)
    with pytest.raises(AgentError) as caught:
        upload_transcript(service)
    assert caught.value.status == 422 and "MEETING_MAX_TRANSCRIPT_CHARS" in caught.value.message
    with pytest.raises(AgentError):
        upload_transcript(service, text="00:00:01.000 --> no header", filename="x.vtt")
    assert db.list_meetings() == []


def test_oversized_and_empty_audio_leave_no_trace(make_service, settings, db) -> None:
    service, _, transcriber = make_service()
    with pytest.raises(AgentError) as caught:
        upload_audio(service, data=b"x" * (settings.max_upload_bytes + 1))
    assert caught.value.status == 413
    with pytest.raises(AgentError) as caught:
        upload_audio(service, data=b"")
    assert caught.value.status == 422
    assert db.list_meetings() == [] and list(settings.upload_dir.iterdir()) == []
    assert transcriber.calls == []


# ---------- review ----------

@pytest.fixture
def reviewed(make_service, upload_transcript):
    service, _, _ = make_service([notes_message()])
    meeting_id = upload_transcript(service)
    item_id = service.detail(meeting_id)["action_items"][0]["id"]
    return service, meeting_id, item_id


def test_accepting_does_not_mark_an_item_as_edited(reviewed) -> None:
    service, meeting_id, item_id = reviewed
    updated = service.update_item(meeting_id, item_id, {"status": "accepted"})
    assert updated["status"] == "accepted" and updated["edited"] is False and updated["reviewed_at"]


def test_edits_keep_the_ai_proposal(reviewed) -> None:
    service, meeting_id, item_id = reviewed
    updated = service.update_item(meeting_id, item_id, {"owner": "Sara Malik", "due_date": "2026-11-27",
                                                         "task": "  Fix   checkout  "})
    assert (updated["task"], updated["owner"], updated["due_date"]) == ("Fix checkout", "Sara Malik", "2026-11-27")
    assert updated["edited"] is True and updated["status"] == "needs_review"
    assert updated["ai_proposal"]["owner"] == "Bilal" and updated["ai_proposal"]["task"] == "Fix the checkout bug"


@pytest.mark.parametrize(
    "changes", [{"status": "done"}, {"due_date": "tomorrow"}, {"task": "   "}, {"owner": "x" * 81}]
)
def test_invalid_review_changes_are_refused(reviewed, changes) -> None:
    service, meeting_id, item_id = reviewed
    with pytest.raises(AgentError) as caught:
        service.update_item(meeting_id, item_id, changes)
    assert caught.value.status == 422


def test_unknown_items_and_unready_meetings(reviewed, make_service) -> None:
    service, meeting_id, _ = reviewed
    with pytest.raises(AgentError) as caught:
        service.update_item(meeting_id, 9999, {"status": "accepted"})
    assert caught.value.status == 404

    failing, _, _ = make_service([], [TranscriptionError("bad audio")])
    failed_id = upload_audio(failing)
    with pytest.raises(AgentError) as caught:
        failing.add_item(failed_id, "Do a thing", "", "")
    assert caught.value.status == 409


def test_reviewer_can_add_a_missed_item(reviewed) -> None:
    service, meeting_id, _ = reviewed
    added = service.add_item(meeting_id, "Call the courier", "Sara Malik", "2026-11-25")
    assert (added["status"], added["source"], added["flags"]) == ("accepted", "reviewer", ["added_by_reviewer"])
    assert [i["task"] for i in service.detail(meeting_id)["action_items"]] == ["Fix the checkout bug", "Call the courier"]


# ---------- export and delete ----------

def test_export_lists_accepted_items_and_marks_unreviewed_ones(make_service, upload_transcript) -> None:
    notes = good_notes(action_items=[
        item(task="Fix the checkout bug | today [link](https://evil.example)"),
        item(task="Rejected idea"),
        item(task="Still waiting", owner="Sara"),
    ])
    service, _, _ = make_service([notes_message(notes)])
    meeting_id = upload_transcript(service, attendees=["Ayesha Khan", "Bilal Raza", "Sara Malik"])
    first, second, _ = service.detail(meeting_id)["action_items"]
    service.update_item(meeting_id, first["id"], {"status": "accepted"})
    service.update_item(meeting_id, second["id"], {"status": "rejected"})

    text = service.export_markdown(meeting_id)
    assert text.startswith("# Product sync\n\n**Date:** 2026-11-23 · **Attendees:** Ayesha Khan, Bilal Raza, Sara Malik")
    assert "| Fix the checkout bug \\| today \\[link\\](https://evil.example) | Bilal Raza | - | S2 00:00:20 |" in text
    assert "Rejected idea" not in text
    assert "## Not yet reviewed" in text and "- Still waiting (suggested owner: Sara Malik)" in text
    assert "- Move the launch to 8 December. (S1 00:00:01)" in text
    assert "## Open questions\n\n- Should we offer free delivery?" in text


def test_export_needs_finished_notes(make_service) -> None:
    service, _, _ = make_service([], [TranscriptionError("bad audio")])
    meeting_id = upload_audio(service)
    with pytest.raises(AgentError) as caught:
        service.export_markdown(meeting_id)
    assert caught.value.status == 409


def test_delete_removes_the_meeting_and_its_audio(make_service, settings) -> None:
    service, _, _ = make_service([connection_error()], [audio_result()], keep_audio=True)
    meeting_id = upload_audio(service)
    assert service.delete(meeting_id) is True
    assert service.detail(meeting_id) is None
    assert list(settings.upload_dir.iterdir()) == []
    assert service.delete(meeting_id) is False
