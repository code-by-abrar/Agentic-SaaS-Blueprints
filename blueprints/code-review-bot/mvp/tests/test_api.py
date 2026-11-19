import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import sample
from tests.fakes import FakeClient, comment, review_message

BILLING = sample("python-billing")


@pytest.fixture
def make_client(settings):
    def _make(responses: list) -> TestClient:
        return TestClient(create_app(settings, client=FakeClient(responses)))

    return _make


def test_health(make_client) -> None:
    body = make_client([]).get("/health").json()
    assert body == {"status": "ok", "model": "claude-opus-5-5", "effort": "high"}


def test_review_is_created_saved_and_listed(make_client) -> None:
    client = make_client([review_message([comment("app/users.py", 14, title="SQL injection")])])

    created = client.post("/api/reviews", json={"title": "Add billing", "diff": BILLING})
    assert created.status_code == 201
    body = created.json()
    assert body["id"].startswith("rev_")
    assert body["verdict"] == "changes_requested"
    assert [c["title"] for c in body["comments"]] == ["Possible secret committed (Hard-coded credential)", "SQL injection"]
    assert body["files"][0]["path"] == "app/users.py"

    fetched = client.get(f"/api/reviews/{body['id']}").json()
    for key in ("verdict", "summary", "comments", "files_reviewed", "files_skipped", "filtered", "usage", "files"):
        assert fetched[key] == body[key], key
    assert "diff_text" not in fetched
    # The stored diff is the redacted one.
    shown = [ln["text"] for h in fetched["files"][0]["hunks"] for ln in h["lines"]]
    assert 'BILLING_API_KEY = "[REDACTED_SECRET]"' in shown
    assert not any("bk_live_" in text for text in shown)

    [listed] = client.get("/api/reviews").json()["reviews"]
    assert listed["id"] == body["id"] and listed["comment_count"] == 2 and listed["title"] == "Add billing"


def test_unknown_review_is_404(make_client) -> None:
    assert make_client([]).get("/api/reviews/rev_nope").status_code == 404


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"diff": ""}, 422),
        ({"diff": "hello, not a diff"}, 422),
        ({"diff": BILLING, "title": "x" * 201}, 422),
    ],
)
def test_bad_input(make_client, payload, status) -> None:
    assert make_client([]).post("/api/reviews", json=payload).status_code == status


def test_too_large_diff_is_413(settings) -> None:
    from dataclasses import replace

    client = TestClient(create_app(replace(settings, max_diff_chars=50), client=FakeClient([])))
    response = client.post("/api/reviews", json={"diff": BILLING})
    assert response.status_code == 413
    assert "CR_MAX_DIFF_CHARS" in response.json()["detail"]


def test_refusal_is_reported_and_nothing_is_saved(make_client) -> None:
    client = make_client([review_message([], stop_reason="refusal", text="")])
    response = client.post("/api/reviews", json={"diff": BILLING})
    assert response.status_code == 422
    assert response.json()["detail"] == "Claude declined to review this diff."
    assert client.get("/api/reviews").json()["reviews"] == []


def _status_error(cls, status: int):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("error", response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize(
    ("error", "status", "detail_start"),
    [
        (_status_error(anthropic.AuthenticationError, 401), 500, "Claude API key is invalid"),
        (_status_error(anthropic.RateLimitError, 429), 503, "Claude is rate limiting"),
        (_status_error(anthropic.InternalServerError, 529), 502, "Claude API error (529)"),
        (anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com")), 502, "Could not reach"),
        (TypeError("Could not resolve authentication method"), 500, "No Claude API key found"),
    ],
)
def test_api_errors_become_clear_http_errors(make_client, error, status, detail_start) -> None:
    response = make_client([error]).post("/api/reviews", json={"diff": BILLING})
    assert response.status_code == status
    assert response.json()["detail"].startswith(detail_start)


def test_unexpected_errors_are_not_hidden(settings) -> None:
    client = TestClient(create_app(settings, client=FakeClient([RuntimeError("boom")])), raise_server_exceptions=False)
    assert client.post("/api/reviews", json={"diff": BILLING}).status_code == 500


def test_samples_are_served_by_name_only(make_client) -> None:
    client = make_client([])
    names = client.get("/api/samples").json()["samples"]
    assert names == ["javascript-orders", "python-billing", "python-refactor"]
    assert client.get("/api/samples/python-billing").text == BILLING
    assert client.get("/api/samples/..%2F..%2Fapp%2Fconfig").status_code == 404
    assert client.get("/api/samples/nope").status_code == 404


def test_index_page(make_client) -> None:
    response = make_client([]).get("/")
    assert response.status_code == 200
    assert "Code Review Bot" in response.text
    assert ".innerHTML" not in response.text  # untrusted text is only ever set with textContent
