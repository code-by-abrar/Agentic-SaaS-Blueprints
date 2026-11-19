"""The HTTP endpoints, with the analysis running inline."""

from __future__ import annotations

from datetime import datetime, timezone

from tests.fakes import GOOD_POST, GOOD_PROPOSAL, PROFILE, analysis_message, follow_up_message


def with_profile(client) -> None:
    assert client.put("/api/profile", json=PROFILE).status_code == 200


def post_job(client, **fields):
    return client.post("/api/jobs", json={"post_text": GOOD_POST, "platform": "Upwork", **fields})


def test_health_works_without_an_api_key(make_app) -> None:
    client, _ = make_app()
    assert client.get("/health").json() == {"status": "ok", "model": "claude-opus-5-5", "follow_up_days": [3, 7]}


def test_profile_round_trip_and_validation(make_app) -> None:
    client, _ = make_app()
    assert client.get("/api/profile").json() == {"profile": None}
    bad = client.put("/api/profile", json={**PROFILE, "timezone": "Pakistan"})
    assert bad.status_code == 422 and "Asia/Karachi" in bad.text
    assert client.put("/api/profile", json={**PROFILE, "rate": 30}).status_code == 422  # unknown fields are refused
    saved = client.put("/api/profile", json={**PROFILE, "skills": ["React", " react ", "Django"]})
    assert saved.json()["profile"]["skills"] == ["React", "Django"]
    assert client.get("/api/profile").json()["profile"]["skills"] == ["React", "Django"]


def test_a_job_needs_a_profile_first(make_app) -> None:
    client, fake = make_app()
    response = post_job(client)
    assert response.status_code == 409 and response.json()["detail"].startswith("Save your profile first")
    assert fake.requests == []


def test_samples_are_served_by_name_only(make_app) -> None:
    client, _ = make_app()
    names = client.get("/api/samples").json()["samples"]
    assert names == [
        "good-fit-booking-dashboard.txt", "local-restaurant-pkr.txt", "lowball-online-store.txt", "profile.json",
        "scam-data-entry.txt",
    ]
    assert client.get("/api/samples/profile.json").json()["name"] == "Hina Qureshi"
    assert client.get("/api/samples/scam-data-entry.txt").text.startswith("Easy data entry")
    for name in ("config.py", "..%2Fapp%2Fconfig.py", "missing.txt"):
        assert client.get(f"/api/samples/{name}").status_code == 404


def test_full_flow_over_http(make_app, clock) -> None:
    client, _ = make_app([analysis_message(), follow_up_message()])
    with_profile(client)
    created = post_job(client, client_timezone="America/New_York", url="https://www.upwork.com/jobs/~01abc")
    assert created.status_code == 202
    job = created.json()
    assert (job["status"], job["fit_score"], job["fit_label"], job["can_mark_sent"]) == ("ready", 95, "strong", True)
    [listed] = client.get("/api/jobs").json()["jobs"]
    assert (listed["id"], listed["stage"], listed["next_follow_up"]) == (job["id"], "new", None)

    edited = client.put(f"/api/jobs/{job['id']}/proposal", json={"text": GOOD_PROPOSAL + " Rate: $30/hr."})
    assert edited.status_code == 200
    [flag] = edited.json()["proposal_flags"]
    assert (flag["code"], flag["blocking"]) == ("price_in_text", False)  # a warning, not a blocker

    sent = client.post(f"/api/jobs/{job['id']}/mark-sent", json={})
    assert sent.status_code == 200 and sent.json()["stage"] == "sent"
    assert client.get("/api/jobs").json()["jobs"][0]["next_follow_up"] == "2026-11-23"

    clock.now = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)
    due = client.get("/api/follow-ups/due").json()
    assert due["today"] == "2026-11-23" and [d["number"] for d in due["due"]] == [1]
    draft = client.post(f"/api/jobs/{job['id']}/follow-ups/1/draft")
    assert draft.status_code == 200 and draft.json()["draft_text"].startswith("Hi again!")
    done = client.patch(f"/api/jobs/{job['id']}/follow-ups/1", json={"status": "done"})
    assert done.json()["status"] == "done"

    replied = client.post(f"/api/jobs/{job['id']}/stage", json={"stage": "replied"})
    assert [f["status"] for f in replied.json()["follow_ups"]] == ["done", "cancelled"]

    assert client.delete(f"/api/jobs/{job['id']}").status_code == 204
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 404


def test_errors_have_clear_status_codes(make_app) -> None:
    client, _ = make_app([analysis_message()])
    with_profile(client)
    job_id = post_job(client).json()["id"]
    cases = [
        (client.post("/api/jobs", json={"post_text": ""}), 422),
        (post_job(client, client_timezone="PST"), 422),
        (client.post(f"/api/jobs/{job_id}/mark-sent", json={"sent_on": "2026-12-01"}), 422),  # in the future
        (client.post(f"/api/jobs/{job_id}/mark-sent", json={"sent_on": "01/12/2026"}), 422),
        (client.post(f"/api/jobs/{job_id}/stage", json={"stage": "hired"}), 422),
        (client.post(f"/api/jobs/{job_id}/stage", json={"stage": "won"}), 409),
        (client.post(f"/api/jobs/{job_id}/retry"), 409),
        (client.post(f"/api/jobs/{job_id}/follow-ups/1/draft"), 404),
        (client.patch(f"/api/jobs/{job_id}/follow-ups/1", json={"status": "sent"}), 422),
        (client.get("/api/jobs/job_missing"), 404),
        (client.put("/api/jobs/job_missing/proposal", json={"text": "hi"}), 404),
        (client.post("/api/jobs/job_missing/mark-sent", json={}), 404),
    ]
    for response, status in cases:
        assert response.status_code == status, (response.request.url, response.text)


def test_blocked_proposal_cannot_be_marked_sent(make_app) -> None:
    client, _ = make_app([analysis_message()])
    with_profile(client)
    job_id = post_job(client).json()["id"]
    edited = client.put(f"/api/jobs/{job_id}/proposal", json={"text": "Dear [Client Name], I have 9 years of experience."})
    assert {f["code"] for f in edited.json()["proposal_flags"]} == {"placeholder", "years_overstated", "missing_phrase"}
    response = client.post(f"/api/jobs/{job_id}/mark-sent", json={})
    assert response.status_code == 409 and "Fix the problems" in response.json()["detail"]


def test_failed_analysis_shows_the_error_and_can_be_retried(make_app) -> None:
    error = TypeError('"Could not resolve authentication method. Expected either api_key or auth_token to be set."')
    client, _ = make_app([error, analysis_message()])
    with_profile(client)
    job = post_job(client).json()
    assert (job["status"], job["error"]) == ("failed", "No Claude API key found. Set ANTHROPIC_API_KEY in .env.")
    retried = client.post(f"/api/jobs/{job['id']}/retry")
    assert retried.status_code == 202 and retried.json()["status"] == "ready"


def test_index_page_is_served(make_app) -> None:
    client, _ = make_app()
    page = client.get("/")
    assert page.status_code == 200 and "Freelancer Assistant" in page.text
    assert ".innerHTML" not in page.text  # job posts are written by strangers: text only, never HTML
