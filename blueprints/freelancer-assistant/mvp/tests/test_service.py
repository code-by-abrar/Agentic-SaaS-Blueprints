"""The pipeline: profile -> post -> analysis -> proposal edits -> sent -> follow-ups."""

from __future__ import annotations

from datetime import date, datetime, timezone

import anthropic
import httpx2
import pytest

from app.db import Database
from app.llm import AgentError
from app.profile import load_profile
from tests.fakes import (
    GOOD_POST,
    GOOD_PROPOSAL,
    LOWBALL_POST,
    PROFILE,
    SCAM_POST,
    analysis_message,
    follow_up_message,
    good_analysis,
    message,
    scam_analysis,
)


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))


def new_job(service, post: str = GOOD_POST, **extra) -> dict:
    fields = {"post_text": post, "platform": "Upwork", "url": "", "client_timezone": "", **extra}
    return service.detail(service.create(**fields))


def sent_job(make_service, responses=()):
    service, client = make_service([analysis_message(), *responses])
    job = new_job(service)
    return service, client, service.mark_sent(job["id"], None)


def codes(flags: list[dict]) -> list[str]:
    return [f["code"] for f in flags]


# ---------- analysis ----------


def test_good_post_is_analysed_scored_and_ready(make_service) -> None:
    service, client = make_service([analysis_message()])
    job = new_job(service)
    assert (job["status"], job["stage"], job["fit_score"], job["fit_label"]) == ("ready", "new", 95, "strong")
    assert job["title"] == "React + Django clinic booking dashboard"
    assert job["proposal_text"] == job["proposal_ai"] == GOOD_PROPOSAL
    assert job["proposal_flags"] == [] and job["can_mark_sent"] is True and job["proposal_edited"] is False
    assert job["evidence_labels"]["K1"] == "React" and job["evidence_labels"]["P1"] == "Clinic booking dashboard"
    assert job["analysis"]["hours"]["overlap_hours"] == 4.0
    # 3,000 input x $4 + 1,500 output x $20, per million tokens
    assert job["usage"] == {"model_calls": 1, "input_tokens": 3000, "output_tokens": 1500, "cache_read_input_tokens": 0,
                            "cache_creation_input_tokens": 0, "cost_usd": 0.042}
    assert "- Today's date: 2026-11-19" in client.requests[0]["messages"][0]["content"]


def test_scam_post_is_avoid(make_service) -> None:
    service, _ = make_service([analysis_message(scam_analysis())])
    job = new_job(service, SCAM_POST)
    assert job["fit_label"] == "avoid"
    kinds = {f["kind"]: f["source"] for f in job["analysis"]["red_flags"]}
    assert kinds == {"upfront_payment": "ai", "unrealistic_pay": "ai", "off_platform": "code", "personal_info": "code"}


def test_lowball_post_hits_the_avoid_list_and_the_money_floor(make_service) -> None:
    analysis = good_analysis(
        job_title="E-commerce website for a clothing brand",
        requirements=[],
        budget={"type": "fixed", "min": 80, "max": 80, "currency": "USD", "quote": "Fixed price: $80 for the whole project"},
        client_hours={"required": False, "timezone": "", "start": "", "end": "", "min_overlap_hours": 0, "quote": ""},
        client_questions=[],
        required_phrases=[],
        proposal={"text": "I can build your store with React and Stripe.", "portfolio_used": []},
    )
    service, _ = make_service([analysis_message(analysis)])
    job = new_job(service, LOWBALL_POST)
    a = job["analysis"]
    assert a["budget"]["status"] == "below_floor"
    assert [h["item"] for h in a["avoid_hits"]] == ["WordPress themes"]  # found by the code backstop
    assert {f["kind"] for f in a["red_flags"]} == {"unpaid_work", "ai_trap"}
    # skills 25 (nothing verified) + budget 0 + hours 15 + deal-breakers 0
    assert (job["fit_score"], job["fit_label"]) == (40, "weak")


def test_no_profile_no_jobs(make_service) -> None:
    service, client = make_service(with_profile=False)
    with pytest.raises(AgentError) as caught:
        new_job(service)
    assert (caught.value.code, caught.value.status) == ("no_profile", 409)
    assert service.db.list_jobs() == [] and client.requests == []


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"post_text": "   \n "}, "empty_post"),
        ({"post_text": "x" * 20_001}, "too_long"),
        ({"url": "upwork.com/jobs/1"}, "bad_url"),
        ({"client_timezone": "EST"}, "bad_timezone"),
        ({"client_timezone": "Mars/Olympus"}, "bad_timezone"),
    ],
)
def test_post_checks_happen_before_any_call(make_service, fields, code) -> None:
    service, client = make_service()
    with pytest.raises(AgentError) as caught:
        new_job(service, **fields)
    assert caught.value.code == code and caught.value.status == 422
    assert service.db.list_jobs() == [] and client.requests == []


def test_platform_is_trimmed_and_capped(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job = new_job(service, platform="  Up   work " + "x" * 50)
    assert job["platform"].startswith("Up work") and len(job["platform"]) == 40


def test_refusal_fails_the_job_but_keeps_the_cost(make_service) -> None:
    service, _ = make_service([message([], "refusal", input_tokens=2500, output_tokens=40)])
    job = new_job(service)
    assert job["status"] == "failed" and job["error"] == "Claude declined to analyse this job post."
    assert job["usage"]["model_calls"] == 1 and job["usage"]["input_tokens"] == 2500
    assert job["can_mark_sent"] is False


def test_api_errors_fail_the_job_with_a_clear_message_and_retry_works(make_service) -> None:
    service, _ = make_service([connection_error(), analysis_message()])
    job = new_job(service)
    assert (job["status"], job["error"]) == ("failed", "Could not reach the Claude API. Please try again.")
    service.retry(job["id"])
    assert service.detail(job["id"])["status"] == "ready"


def test_missing_api_key_gives_a_setup_message(make_service) -> None:
    error = TypeError('"Could not resolve authentication method. Expected either api_key or auth_token to be set."')
    service, _ = make_service([error])
    job = new_job(service)
    assert job["error"] == "No Claude API key found. Set ANTHROPIC_API_KEY in .env."


def test_unexpected_crash_still_ends_in_failed(make_service) -> None:
    service, _ = make_service([ValueError("boom")])
    assert new_job(service)["error"] == "Unexpected error. See the server log."


def test_only_failed_jobs_can_be_retried(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job = new_job(service)
    with pytest.raises(AgentError) as caught:
        service.retry(job["id"])
    assert caught.value.code == "not_failed"


def test_interrupted_analyses_fail_at_startup(db: Database) -> None:
    job_id = db.create_job(post_text="post", platform="", url="", client_timezone="")
    assert db.fail_interrupted() == 1
    job = db.get_job(job_id)
    assert job["status"] == "failed" and job["error"].startswith("Interrupted")


def test_evidence_labels_come_from_the_profile_the_analysis_used(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job = new_job(service)
    # The freelancer reorders their skills afterwards: K1 now means something else.
    service.save_profile(load_profile({**PROFILE, "skills": ["Python", "React"]}))
    assert service.detail(job["id"])["evidence_labels"]["K1"] == "React"


# ---------- the proposal ----------


def test_every_edit_is_checked_again(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job_id = new_job(service)["id"]
    edited = service.update_proposal(job_id, GOOD_PROPOSAL + "\n\nMore work: https://my-other-site.example.com")
    assert codes(edited["proposal_flags"]) == ["unknown_link"]
    assert edited["can_mark_sent"] is False and edited["proposal_edited"] is True
    with pytest.raises(AgentError) as caught:
        service.mark_sent(job_id, None)
    assert caught.value.code == "blocking_flags"

    # Going back to the AI draft clears the flag and the "edited" mark.
    restored = service.update_proposal(job_id, "  " + GOOD_PROPOSAL + "\n")
    assert restored["proposal_flags"] == [] and restored["proposal_edited"] is False
    assert restored["proposal_ai"] == GOOD_PROPOSAL


def test_removing_the_required_phrase_blocks_sending(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job_id = new_job(service)["id"]
    edited = service.update_proposal(job_id, GOOD_PROPOSAL.replace("Physio clinics", "Clinics"))
    assert codes(edited["proposal_flags"]) == ["missing_phrase"]


def test_a_link_added_to_the_profile_becomes_allowed(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job_id = new_job(service)["id"]
    text = GOOD_PROPOSAL + "\n\nLive demo: https://demo.example.com/physio"
    assert codes(service.update_proposal(job_id, text)["proposal_flags"]) == ["unknown_link"]
    service.save_profile(load_profile({**PROFILE, "links": [*PROFILE["links"], "https://demo.example.com/physio"]}))
    assert service.update_proposal(job_id, text)["proposal_flags"] == []


def test_mark_sent_schedules_reminders_on_weekdays(make_service) -> None:
    _, _, job = sent_job(make_service)
    assert (job["stage"], job["sent_on"], job["can_mark_sent"]) == ("sent", "2026-11-19", False)
    # Thursday + 3 days is a Sunday, so the first reminder moves to Monday.
    assert [(f["number"], f["due_on"], f["status"]) for f in job["follow_ups"]] == [
        (1, "2026-11-23", "pending"), (2, "2026-11-26", "pending"),
    ]


def test_a_sent_proposal_is_frozen(make_service) -> None:
    service, _, job = sent_job(make_service)
    with pytest.raises(AgentError) as caught:
        service.update_proposal(job["id"], "new text")
    assert caught.value.code == "already_sent"
    with pytest.raises(AgentError):
        service.mark_sent(job["id"], None)


@pytest.mark.parametrize(
    ("sent_on", "ok"),
    [(date(2026, 11, 20), False), (date(2026, 10, 19), False), (date(2026, 10, 20), True), (date(2026, 11, 19), True)],
)
def test_sent_date_limits(make_service, sent_on, ok) -> None:
    service, _ = make_service([analysis_message()])
    job_id = new_job(service)["id"]
    if ok:
        assert service.mark_sent(job_id, sent_on)["sent_on"] == sent_on.isoformat()
    else:
        with pytest.raises(AgentError) as caught:
            service.mark_sent(job_id, sent_on)
        assert caught.value.code == "bad_date"


def test_backdated_proposal_gets_reminders_from_its_real_date(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job = service.mark_sent(new_job(service)["id"], date(2026, 10, 20))  # a Tuesday
    assert [f["due_on"] for f in job["follow_ups"]] == ["2026-10-23", "2026-10-27"]
    assert len(service.due_follow_ups()) == 2  # both are already overdue


# ---------- stages ----------


def test_stage_rules(make_service) -> None:
    service, _ = make_service([analysis_message()])
    job_id = new_job(service)["id"]
    for stage, code in (("won", "bad_stage"), ("sent", "use_mark_sent")):
        with pytest.raises(AgentError) as caught:
            service.set_stage(job_id, stage)
        assert caught.value.code == code
    assert service.set_stage(job_id, "skipped")["stage"] == "skipped"
    assert service.set_stage(job_id, "new")["stage"] == "new"


def test_a_reply_cancels_pending_reminders(make_service) -> None:
    service, _, job = sent_job(make_service)
    replied = service.set_stage(job["id"], "replied")
    assert [f["status"] for f in replied["follow_ups"]] == ["cancelled", "cancelled"]
    assert service.set_stage(job["id"], "won")["stage"] == "won"
    with pytest.raises(AgentError) as caught:
        service.set_stage(job["id"], "lost")
    assert caught.value.code == "bad_stage"
    with pytest.raises(AgentError) as caught:
        service.draft_follow_up(job["id"], 1)
    assert caught.value.code == "not_pending"


def test_unfinished_analysis_cannot_change_stage(make_service) -> None:
    service, _ = make_service([connection_error()])
    with pytest.raises(AgentError) as caught:
        service.set_stage(new_job(service)["id"], "skipped")
    assert caught.value.code == "not_ready"


# ---------- follow-ups ----------


def test_reminders_become_due_and_claude_drafts_them(make_service, clock) -> None:
    service, client, job = sent_job(make_service, [follow_up_message(), follow_up_message("Last note from me.")])
    assert service.due_follow_ups() == []

    clock.now = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)  # Monday, 11:00 in Karachi
    [due] = service.due_follow_ups()
    assert (due["job_id"], due["number"], due["total"], due["due_on"]) == (job["id"], 1, 2, "2026-11-23")

    draft = service.draft_follow_up(job["id"], 1)
    assert draft["draft_text"].startswith("Hi again!") and draft["draft_flags"] == []
    request = client.requests[1]
    assert request["output_config"]["effort"] == "low"
    assert "This is follow-up 1 of 2." in request["system"]
    assert "Days since the proposal was sent: 4" in request["messages"][0]["content"]
    assert service.detail(job["id"])["usage"]["model_calls"] == 2

    done = service.update_follow_up(job["id"], 1, text=None, status="done")
    assert (done["status"], done["done_on"]) == ("done", "2026-11-23")
    assert service.due_follow_ups() == []

    clock.now = datetime(2026, 11, 26, 6, 0, tzinfo=timezone.utc)
    service.draft_follow_up(job["id"], 2)
    assert "It is the last one" in client.requests[2]["system"]


def test_follow_up_with_a_blocking_flag_cannot_be_marked_done(make_service) -> None:
    service, _, job = sent_job(make_service)
    saved = service.update_follow_up(job["id"], 1, text="Hi [Client Name], any news?", status=None)
    assert codes(saved["draft_flags"]) == ["placeholder"]
    with pytest.raises(AgentError) as caught:
        service.update_follow_up(job["id"], 1, text=None, status="done")
    assert caught.value.code == "blocking_flags"
    # Fixing the text and marking it done can happen in one request.
    fixed = service.update_follow_up(job["id"], 1, text="Hi, any news on the dashboard?", status="done")
    assert fixed["status"] == "done"
    assert service.update_follow_up(job["id"], 2, text=None, status="skipped")["status"] == "skipped"


def test_follow_up_refusal_keeps_its_cost(make_service) -> None:
    service, _, job = sent_job(make_service, [message([], "refusal", input_tokens=800, output_tokens=10)])
    with pytest.raises(AgentError) as caught:
        service.draft_follow_up(job["id"], 1)
    assert caught.value.code == "refused"
    usage = service.detail(job["id"])["usage"]
    assert usage["model_calls"] == 2 and usage["input_tokens"] == 3800


def test_unknown_follow_up(make_service) -> None:
    service, _, job = sent_job(make_service)
    with pytest.raises(AgentError) as caught:
        service.draft_follow_up(job["id"], 3)
    assert (caught.value.code, caught.value.status) == ("not_found", 404)


# ---------- dates, deletion ----------


def test_today_is_the_freelancers_date(make_service, clock) -> None:
    service, _ = make_service()
    clock.now = datetime(2026, 11, 19, 20, 0, tzinfo=timezone.utc)  # 01:00 on Friday in Karachi
    assert service.today() == date(2026, 11, 20)


def test_today_without_a_profile_is_utc(make_service, clock) -> None:
    service, _ = make_service(with_profile=False)
    clock.now = datetime(2026, 11, 19, 20, 0, tzinfo=timezone.utc)
    assert service.today() == date(2026, 11, 19)


def test_delete_removes_the_job_and_its_reminders(make_service) -> None:
    service, _, job = sent_job(make_service)
    assert service.delete(job["id"]) is True
    assert service.detail(job["id"]) is None
    assert service.db.list_follow_ups(job["id"]) == []
    assert service.delete(job["id"]) is False


def test_a_broken_saved_profile_is_reported_not_crashed(make_service) -> None:
    service, _ = make_service()
    service.db.save_profile({"name": "No skills"})
    with pytest.raises(AgentError) as caught:
        service.require_profile()
    assert caught.value.code == "bad_profile"
