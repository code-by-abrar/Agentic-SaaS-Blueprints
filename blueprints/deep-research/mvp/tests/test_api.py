import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.research import InlineExecutor
from tests.conftest import TODAY
from tests.fakes import FakeClient, message, plan_message, report_message, worker_turn


@pytest.fixture
def make_client(settings):
    def _make(responses: list) -> TestClient:
        app = create_app(settings, client=FakeClient(responses), executor=InlineExecutor(), today=lambda: TODAY)
        return TestClient(app)

    return _make


def test_health(make_client) -> None:
    body = make_client([]).get("/health").json()
    assert body == {"status": "ok", "model": "claude-opus-5-5", "worker_model": "claude-opus-5-5"}


def test_plan_approve_and_read_the_report(make_client) -> None:
    client = make_client([plan_message(["How fast?"], title="Solar"), worker_turn(), report_message()])

    created = client.post("/api/research", json={"question": "How fast is rooftop solar growing?"})
    assert created.status_code == 201
    job = created.json()
    assert job["id"].startswith("job_")
    assert job["status"] == "awaiting_approval"
    assert job["title"] == "Solar"
    assert job["report"] is None

    started = client.post(f"/api/research/{job['id']}/start", json={})
    assert started.status_code == 202
    # The test runs background work inline, so the job is already finished.
    done = client.get(f"/api/research/{job['id']}").json()
    assert done["status"] == "done"
    assert done["report"]["markdown"].startswith("# Solar in 2025")
    assert done["sources"][0]["findings"][0]["quote_checked"] is True

    listed = client.get("/api/research").json()["jobs"]
    assert [j["id"] for j in listed] == [job["id"]]

    transcript = client.get(f"/api/research/{job['id']}/tasks/0/transcript").json()
    assert transcript["question"] == "How fast?"
    assert [m["role"] for m in transcript["messages"]] == ["user", "assistant"]


def test_input_validation_and_unknown_ids(make_client) -> None:
    client = make_client([plan_message(["Q?"])])
    assert client.post("/api/research", json={"question": "short"}).status_code == 422
    assert client.post("/api/research", json={"question": "x" * 2001}).status_code == 422
    assert client.get("/api/research/job_missing").status_code == 404
    assert client.post("/api/research/job_missing/start", json={}).status_code == 404

    job_id = client.post("/api/research", json={"question": "A real question here?"}).json()["id"]
    assert client.post(f"/api/research/{job_id}/start", json={"sub_questions": []}).status_code == 422
    assert client.get(f"/api/research/{job_id}/tasks/7/transcript").status_code == 404


def test_starting_twice_is_a_conflict(make_client) -> None:
    client = make_client([plan_message(["Q?"]), worker_turn(), report_message()])
    job_id = client.post("/api/research", json={"question": "A real question here?"}).json()["id"]
    assert client.post(f"/api/research/{job_id}/start", json={}).status_code == 202
    second = client.post(f"/api/research/{job_id}/start", json={})
    assert second.status_code == 409


def test_planner_refusal_is_a_422(make_client) -> None:
    response = make_client([message([], "refusal")]).post("/api/research", json={"question": "Something declined"})
    assert response.status_code == 422
    assert "declined" in response.json()["detail"]


def test_rate_limit_becomes_503(make_client) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("rate limited", response=httpx.Response(429, request=request), body=None)
    response = make_client([error]).post("/api/research", json={"question": "A real question here?"})
    assert response.status_code == 503


def test_missing_api_key_gives_a_clear_message(make_client) -> None:
    error = TypeError("Could not resolve authentication method. Expected one of api_key ...")
    response = make_client([error]).post("/api/research", json={"question": "A real question here?"})
    assert response.status_code == 500
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_index_page(make_client) -> None:
    page = make_client([]).get("/")
    assert page.status_code == 200
    assert "Deep Research" in page.text
