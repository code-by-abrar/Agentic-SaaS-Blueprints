from fastapi.testclient import TestClient

from app.db import Database
from app.main import create_app
from tests.fakes import MEETING_DATE, VTT, FakeClient, FakeTranscriber, audio_result, notes_message

FORM = {"consent": "true", "meeting_date": MEETING_DATE, "title": "Weekly sync"}


def post(client, data=None, filename="sync.vtt", content: bytes | str = VTT, **form):
    fields = {**FORM, **form} if data is None else data
    body = content.encode() if isinstance(content, str) else content
    return client.post("/api/meetings", data=fields, files={"file": (filename, body)})


def test_health_works_without_an_api_key(make_app) -> None:
    client, _, _ = make_app()
    assert client.get("/health").json() == {
        "status": "ok", "model": "claude-opus-5-5", "whisper_model": "tiny", "whisper_loaded": False
    }


def test_consent_is_required(make_app) -> None:
    client, _, _ = make_app()
    response = post(client, data={"meeting_date": MEETING_DATE})
    assert response.status_code == 422
    assert "agreed to it being recorded" in response.json()["detail"]
    assert client.get("/api/meetings").json() == {"meetings": []}


def test_full_review_flow_over_http(make_app) -> None:
    client, fake, _ = make_app([notes_message()])
    created = post(client, attendees="Ayesha Khan, bilal raza\nAyesha Khan")
    assert created.status_code == 202
    meeting = created.json()
    assert meeting["status"] == "review"
    assert meeting["attendees"] == ["Ayesha Khan", "bilal raza"]
    assert "Attendees from the user: Ayesha Khan, bilal raza" in fake.requests[0]["messages"][0]["content"]

    item_id = meeting["action_items"][0]["id"]
    listed = client.get("/api/meetings").json()["meetings"]
    assert listed[0]["items_to_review"] == 1

    accepted = client.patch(f"/api/meetings/{meeting['id']}/action-items/{item_id}", json={"status": "accepted"})
    assert accepted.status_code == 200 and accepted.json()["status"] == "accepted"
    added = client.post(f"/api/meetings/{meeting['id']}/action-items", json={"task": "Call the courier"})
    assert added.status_code == 201 and added.json()["source"] == "reviewer"

    export = client.get(f"/api/meetings/{meeting['id']}/export.md")
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("text/markdown")
    assert f'filename="{meeting["id"]}-minutes.md"' in export.headers["content-disposition"]
    assert "| Fix the checkout bug | bilal raza |" in export.text
    assert "| Call the courier | Unassigned | - | added by reviewer |" in export.text

    assert client.delete(f"/api/meetings/{meeting['id']}").status_code == 204
    assert client.get(f"/api/meetings/{meeting['id']}").status_code == 404
    assert client.delete(f"/api/meetings/{meeting['id']}").status_code == 404


def test_audio_upload_over_http(make_app) -> None:
    client, _, transcriber = make_app([notes_message()], [audio_result()])
    response = post(client, filename="voice-note.ogg", content=b"OggS fake audio", language="ur", notes_language="roman-ur")
    assert response.status_code == 202
    meeting = response.json()
    assert (meeting["source_kind"], meeting["source_name"], meeting["status"]) == ("audio", "voice-note.ogg", "review")
    assert transcriber.calls[0]["language"] == "ur"


def test_upload_validation(make_app) -> None:
    client, _, _ = make_app()
    assert post(client, filename="minutes.docx", content=b"PK").status_code == 415
    assert post(client, meeting_date="23/11/2026").status_code == 422
    assert post(client, notes_language="fr").status_code == 422
    assert post(client, language="english").status_code == 422
    assert post(client, attendees="x" * 81).status_code == 422
    assert post(client, title="t" * 201).status_code == 422
    bad = post(client, content="hello", filename="x.vtt")
    assert bad.status_code == 422 and "WEBVTT" in bad.json()["detail"]
    assert client.get("/api/meetings").json() == {"meetings": []}


def test_oversized_uploads_are_refused(make_app, settings) -> None:
    client, _, _ = make_app()
    # Refused from the Content-Length header, before the file is read.
    early = post(client, filename="big.mp3", content=b"x" * (settings.max_upload_bytes + 1_500_000))
    assert early.status_code == 413
    # Slightly over the limit: passes the header check, refused while being copied.
    late = post(client, filename="big.mp3", content=b"x" * (settings.max_upload_bytes + 10))
    assert late.status_code == 413 and "MEETING_MAX_UPLOAD_MB" in late.json()["detail"]
    assert client.get("/api/meetings").json() == {"meetings": []}


def test_review_errors_over_http(make_app) -> None:
    client, _, _ = make_app([notes_message()])
    meeting = post(client).json()
    url = f"/api/meetings/{meeting['id']}/action-items/{meeting['action_items'][0]['id']}"
    assert client.patch(url, json={"status": "done"}).status_code == 422
    assert client.patch(url, json={"due_date": "tomorrow"}).status_code == 422
    assert client.patch(f"/api/meetings/{meeting['id']}/action-items/999", json={"status": "accepted"}).status_code == 404
    assert client.post(f"/api/meetings/{meeting['id']}/retry").status_code == 409
    assert client.post("/api/meetings/mtg_nope/retry").status_code == 404
    assert client.get("/api/meetings/mtg_nope/export.md").status_code == 404


def test_failed_meeting_can_be_retried_over_http(make_app) -> None:
    client, _, _ = make_app([TypeError("Could not resolve authentication method"), notes_message()])
    meeting = post(client).json()
    assert meeting["status"] == "failed" and "ANTHROPIC_API_KEY" in meeting["error"]
    retried = client.post(f"/api/meetings/{meeting['id']}/retry")
    assert retried.status_code == 202 and retried.json()["status"] == "review"


def test_jobs_interrupted_by_a_restart_are_marked_failed(settings) -> None:
    db = Database(settings.db_path)
    db.init()
    meeting_id = db.create_meeting(title="t", meeting_date=None, attendees=[], source_kind="audio",
                                   source_name="a.mp3", language="", notes_language="en")
    db.set_status(meeting_id, "transcribing")

    client = TestClient(create_app(settings, client=FakeClient(), transcriber=FakeTranscriber()))
    meeting = client.get(f"/api/meetings/{meeting_id}").json()
    assert meeting["status"] == "failed"
    assert meeting["error"].startswith("Interrupted")


def test_demo_page_is_served(make_app) -> None:
    client, _, _ = make_app()
    response = client.get("/")
    assert response.status_code == 200
    assert "Meeting Assistant" in response.text
