"""HTTP endpoints, voice turns, limits and the front desk."""

from __future__ import annotations

import pytest

from app.llm import AgentError
from app.transcribe import TranscriptionError
from tests.fakes import TOMORROW, calls, hold_args, reply

WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 4000  # a few KB that look like a WebM header; the fake STT doesn't decode it


def start(client, language="en"):
    response = client.post("/api/calls", json={"language": language})
    assert response.status_code == 201, response.text
    return response.json()


def test_health_and_business_without_an_api_key(make_app) -> None:
    client, fake, _ = make_app()
    health = client.get("/health").json()
    assert health["status"] == "ok" and health["business"] == "Raftaar Auto Care" and health["effort"] == "low"
    biz = client.get("/api/business").json()
    assert biz["today"] == "2026-11-23" and len(biz["services"]) == 6
    assert client.get("/").status_code == 200
    assert fake.requests == []


def test_greeting_is_fixed_text_with_no_model_call(make_app) -> None:
    client, fake, _ = make_app()
    call = start(client)
    [hello] = call["turns"]
    assert hello["source"] == "greeting" and "AI assistant" in hello["reply_text"]
    assert hello["reply_text"].startswith("Hello, Raftaar Auto Care.")
    urdu = start(client, "ur")["turns"][0]
    assert urdu["reply_lang"] == "ur" and "AI اسسٹنٹ" in urdu["reply_text"]
    assert fake.requests == []
    assert client.post("/api/calls", json={"language": "fr"}).status_code == 422


def test_text_turn(make_app) -> None:
    client, fake, stt = make_app([reply("Sure, which day?")])
    call = start(client)
    response = client.post(f"/api/calls/{call['id']}/turns", data={"text": "  Oil   change please "})
    assert response.status_code == 200, response.text
    body = response.json()
    turn = body["last_turn"]
    assert (turn["caller_text"], turn["source"], turn["stt_ms"]) == ("Oil change please", "text", None)
    assert turn["reply_text"] == "Sure, which day?" and turn["llm_ms"] >= 0
    assert body["usage"]["model_calls"] == 1 and body["usage"]["cost_usd"] > 0
    assert "history" not in body  # thinking signatures stay on the server
    assert stt.calls == []


def test_voice_turn_transcribes_on_this_machine_and_deletes_the_clip(make_app, settings) -> None:
    client, fake, stt = make_app([reply("Tomorrow at 9 is free.")], heard=["Oil change tomorrow morning"])
    call = start(client, "ur")
    response = client.post(f"/api/calls/{call['id']}/turns", files={"audio": ("clip.webm", WEBM, "audio/webm")})
    assert response.status_code == 200, response.text
    turn = response.json()["last_turn"]
    assert (turn["caller_text"], turn["source"]) == ("Oil change tomorrow morning", "voice")
    assert turn["stt_ms"] is not None
    [heard] = stt.calls
    assert heard["exists"] and heard["bytes"] == WEBM and heard["language"] == "ur" and heard["max_seconds"] == 30
    assert heard["hint"].startswith("Raftaar Auto Care. Engine oil change, Full general service")
    assert list(settings.upload_dir.iterdir()) == []
    assert fake.requests[0]["messages"][0]["content"] == "Oil change tomorrow morning"


def test_keep_audio_keeps_the_clip(make_app, settings) -> None:
    client, _, _ = make_app([reply("Ji.")], heard=["Hello"], keep_audio=True)
    call = start(client)
    client.post(f"/api/calls/{call['id']}/turns", files={"audio": ("clip.webm", WEBM, "audio/webm")})
    assert len(list(settings.upload_dir.iterdir())) == 1


def test_speech_to_text_errors_cost_no_turn(make_app) -> None:
    client, fake, _ = make_app(heard=[TranscriptionError("I couldn't hear any speech. Hold the button while you talk.")])
    call = start(client)
    response = client.post(f"/api/calls/{call['id']}/turns", files={"audio": ("clip.webm", WEBM, "audio/webm")})
    assert response.status_code == 422
    assert response.json()["detail"] == "I couldn't hear any speech. Hold the button while you talk."
    assert client.get(f"/api/calls/{call['id']}").json()["turns"][-1]["turn_no"] == 0
    assert fake.requests == []


def test_upload_checks(make_app, settings) -> None:
    client, _, _ = make_app(max_upload_kb=2)
    call_id = start(client)["id"]
    url = f"/api/calls/{call_id}/turns"
    # 4 KB is over the 2 KB limit: caught while the clip is copied to disk, then deleted.
    response = client.post(url, files={"audio": ("clip.webm", WEBM, "audio/webm")})
    assert response.status_code == 413 and response.json()["detail"] == "That recording is too large."
    assert list(settings.upload_dir.iterdir()) == []
    client2, _, _ = make_app()
    call_id = start(client2)["id"]
    url = f"/api/calls/{call_id}/turns"
    assert client2.post(url, files={"audio": ("clip.exe", WEBM, "audio/webm")}).status_code == 415
    assert client2.post(url, data={"text": "hi"}, files={"audio": ("clip.webm", WEBM, "audio/webm")}).status_code == 422
    assert client2.post(url, data={"text": "   "}).status_code == 422
    assert client2.post(url, data={"text": "x" * 1001}).status_code == 422


def test_unknown_and_ended_calls(make_app) -> None:
    client, _, _ = make_app()
    assert client.post("/api/calls/nope/turns", data={"text": "hi"}).status_code == 404
    assert client.get("/api/calls/nope").status_code == 404
    call_id = start(client)["id"]
    ended = client.post(f"/api/calls/{call_id}/end").json()
    assert (ended["status"], ended["end_reason"]) == ("ended", "caller_hung_up")
    response = client.post(f"/api/calls/{call_id}/turns", data={"text": "hello?"})
    assert response.status_code == 409 and "ended" in response.json()["detail"]


def test_hanging_up_releases_the_held_slot(make_app, db) -> None:
    client, _, _ = make_app([calls(("hold_slot", hold_args("10:00"))), reply("Shall I confirm?")])
    call_id = start(client)["id"]
    body = client.post(f"/api/calls/{call_id}/turns", data={"text": "Book it"}).json()
    hold_id = body["last_turn"]["tools"][0]["changed"][0]
    assert body["hold"]["start"] == "10:00"
    client.post(f"/api/calls/{call_id}/end")
    assert db.get_hold(hold_id)["status"] == "released"


def test_turn_limit_ends_the_call(make_app) -> None:
    client, _, _ = make_app([reply("One."), reply("Two.")], max_turns=2)
    call_id = start(client)["id"]
    for word in ("one", "two"):
        assert client.post(f"/api/calls/{call_id}/turns", data={"text": word}).status_code == 200
    response = client.post(f"/api/calls/{call_id}/turns", data={"text": "three"})
    assert response.status_code == 409 and "turn limit" in response.json()["detail"]
    assert client.get(f"/api/calls/{call_id}").json()["end_reason"] == "turn_limit"


def test_a_second_turn_while_one_is_running_is_refused(make_service) -> None:
    service, _, _ = make_service()
    call_id = service.start_call("en")["id"]
    lock = service._lock(call_id)
    lock.acquire()
    try:
        with pytest.raises(AgentError) as info:
            service.take_turn(call_id, text="hi")
        assert info.value.status == 409
    finally:
        lock.release()


def test_front_desk_day_sheet_calls_and_callbacks(make_app) -> None:
    client, fake, _ = make_app()
    call_id = start(client)["id"]
    fake.script(calls(("hold_slot", hold_args("10:00"))), reply("Shall I confirm?"))
    body = client.post(f"/api/calls/{call_id}/turns", data={"text": "Book 10"}).json()
    hold_id = body["last_turn"]["tools"][0]["changed"][0]
    fake.script(calls(("confirm_booking", {"hold_id": hold_id}),
                      ("request_callback", {"name": "Ali", "phone": "03001234567", "reason": "Asked about tyres."})),
                reply("Booked. Someone will call about tyres."))
    client.post(f"/api/calls/{call_id}/turns", data={"text": "Yes. Also tyres?"})

    sheet = client.get(f"/api/bookings?day={TOMORROW}").json()
    assert sheet["day"] == "Tuesday 24 November" and sheet["open"] == ["09:00-19:00"] and sheet["bays"] == 3
    [booking] = sheet["bookings"]
    assert (booking["start"], booking["end"], booking["phone"], booking["status"]) == (
        "10:00", "10:30", "0300-1234567", "booked")
    assert client.get("/api/bookings").json()["date"] == "2026-11-23"
    assert client.get("/api/bookings?day=soon").status_code == 422

    [listed] = client.get("/api/calls").json()["calls"]
    assert (listed["bookings"], listed["callbacks"], listed["turns"]) == (1, 1, 2)

    [callback] = client.get("/api/callbacks").json()["callbacks"]
    assert callback["reason"] == "Asked about tyres." and callback["phone"] == "0300-1234567"
    assert client.post(f"/api/callbacks/{callback['id']}/done").json() == {"ok": True}
    assert client.post(f"/api/callbacks/{callback['id']}/done").status_code == 404
    assert client.get("/api/callbacks").json()["callbacks"] == []
    assert len(client.get("/api/callbacks?status=all").json()["callbacks"]) == 1
    assert client.get("/api/callbacks?status=maybe").status_code == 422
