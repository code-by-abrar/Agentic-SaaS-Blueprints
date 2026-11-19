import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.fakes import FakeClient, message, photo_b64, text, tool_use

DIAGNOSIS = {"crop": "wheat", "problem_id": "wheat-yellow-rust", "confidence": "high", "observed_signs": "stripes"}


@pytest.fixture
def make_client(settings):
    def _make(responses: list, **overrides) -> TestClient:
        from dataclasses import replace

        return TestClient(create_app(replace(settings, **overrides), client=FakeClient(responses)))

    return _make


def diagnosis(confidence: str = "high") -> list:
    return [
        message([tool_use("t1", "record_diagnosis", dict(DIAGNOSIS, confidence=confidence))], "tool_use"),
        message([text("Ye peeli kungi lagti hai.")]),
    ]


def test_health(make_client) -> None:
    body = make_client([]).get("/health").json()
    assert body == {"status": "ok", "model": "claude-opus-5-5", "crops": 6, "problems": 11}


def test_page_is_served(make_client) -> None:
    response = make_client([]).get("/")
    assert response.status_code == 200 and "Kisan" in response.text and "professional" in response.text


def test_guide_summary(make_client) -> None:
    body = make_client([]).get("/api/guide").json()
    assert "NOT been reviewed" in body["about"]
    wheat = next(c for c in body["crops"] if c["id"] == "wheat")
    assert wheat["problems"] == ["Peeli kungi (zard zang) (Yellow (stripe) rust)", "Bhoori kungi (Leaf (brown) rust)"]
    assert len(body["any_crop"]) == 2


def test_chat_with_a_photo_returns_cards(make_client) -> None:
    client = make_client(diagnosis())
    response = client.post("/api/chat", json={"message": "gandum", "images": [photo_b64()]})
    assert response.status_code == 200
    body = response.json()
    [photo_id] = body["photo_ids"]
    [card] = body["cards"]
    assert card["status"] == "advised" and card["safety"]

    served = client.get(f"/api/photos/{photo_id}")
    assert served.status_code == 200 and served.headers["content-type"] == "image/jpeg"
    assert served.content[:3] == b"\xff\xd8\xff"


def test_chat_continues_a_conversation(make_client) -> None:
    client = make_client([message([text("Fasal kaun si hai?")]), message([text("Shukriya.")])])
    first = client.post("/api/chat", json={"images": [photo_b64()]}).json()
    second = client.post("/api/chat", json={"conversation_id": first["conversation_id"], "message": "gandum"})
    assert second.status_code == 200 and second.json()["reply"] == "Shukriya."


def test_empty_message_without_photo_is_refused(make_client) -> None:
    response = make_client([]).post("/api/chat", json={"message": "   "})
    assert response.status_code == 422


def test_message_length_is_validated(make_client) -> None:
    assert make_client([]).post("/api/chat", json={"message": "x" * 2001}).status_code == 422


def test_too_many_photos_in_one_message(make_client) -> None:
    images = [photo_b64(color=(i, 100, 50)) for i in range(4)]
    response = make_client([]).post("/api/chat", json={"images": images})
    assert response.status_code == 422 and "3 se zyada" in response.json()["detail"]


def test_broken_photo_is_refused_before_anything_is_stored(make_client, db) -> None:
    client = make_client([])
    response = client.post("/api/chat", json={"message": "dekho", "images": ["data:image/jpeg;base64,aGVsbG8="]})
    assert response.status_code == 422 and "JPG" in response.json()["detail"]
    assert client.get("/api/cases").json()["cases"] == []


def test_photo_limit_per_conversation(make_client) -> None:
    client = make_client([message([text("Ji.")]), message([text("Ji.")])], max_photos_per_conversation=2)
    first = client.post("/api/chat", json={"images": [photo_b64(color=(1, 1, 1)), photo_b64(color=(2, 2, 2))]})
    conversation_id = first.json()["conversation_id"]

    # Sending one of the same photos again is fine: it is stored once.
    again = client.post("/api/chat", json={"conversation_id": conversation_id, "images": [photo_b64(color=(1, 1, 1))]})
    assert again.status_code == 200 and again.json()["photo_ids"] == [first.json()["photo_ids"][0]]

    third = client.post("/api/chat", json={"conversation_id": conversation_id, "images": [photo_b64(color=(3, 3, 3))]})
    assert third.status_code == 422 and "nayi guftagu" in third.json()["detail"]


def test_unknown_conversation(make_client) -> None:
    response = make_client([]).post("/api/chat", json={"conversation_id": "conv_nope", "message": "hi"})
    assert response.status_code == 404
    assert make_client([]).get("/api/conversations/conv_nope/cases").status_code == 404


def test_expert_review_flow(make_client) -> None:
    client = make_client(diagnosis(confidence="medium"))
    chat = client.post("/api/chat", json={"message": "gandum", "images": [photo_b64()]}).json()
    [card] = chat["cards"]
    assert card["status"] == "expert_review" and card["treatment"] == []

    [queued] = client.get("/api/cases?status=expert_review").json()["cases"]
    assert queued["case_id"] == card["case_id"]
    assert queued["photo_ids"] == chat["photo_ids"] and queued["observed_signs"] == "stripes"
    assert queued["farmer_text"] == "gandum" and queued["confidence"] == "medium"

    reviewed = client.post(f"/api/cases/{card['case_id']}/review", json={"note": "Haan, peeli kungi hai."})
    assert reviewed.status_code == 200 and reviewed.json()["status"] == "reviewed"
    assert client.get("/api/cases?status=expert_review").json()["cases"] == []
    # A review is final.
    assert client.post(f"/api/cases/{card['case_id']}/review", json={"note": "again"}).status_code == 409

    [farmer_view] = client.get(f"/api/conversations/{chat['conversation_id']}/cases").json()["cases"]
    assert farmer_view["status"] == "reviewed" and farmer_view["expert_note"] == "Haan, peeli kungi hai."


def test_advised_cases_cannot_be_reviewed(make_client) -> None:
    client = make_client(diagnosis(confidence="high"))
    case_id = client.post("/api/chat", json={"message": "gandum", "images": [photo_b64()]}).json()["cards"][0]["case_id"]
    response = client.post(f"/api/cases/{case_id}/review", json={"note": "ok"})
    assert response.status_code == 409 and "advised" in response.json()["detail"]


def test_review_validation_and_unknown_ids(make_client) -> None:
    client = make_client([])
    assert client.post("/api/cases/K-NOPE00/review", json={"note": "x"}).status_code == 404
    assert client.post("/api/cases/K-NOPE00/review", json={"note": ""}).status_code == 422
    assert client.get("/api/cases/K-NOPE00").status_code == 404
    assert client.get("/api/photos/P-NOPE00").status_code == 404
    assert client.get("/api/cases?status=done").status_code == 422


def test_rate_limit_becomes_503(make_client) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("rate limited", response=httpx2.Response(429, request=request), body=None)
    response = make_client([error]).post("/api/chat", json={"message": "hi"})
    assert response.status_code == 503
