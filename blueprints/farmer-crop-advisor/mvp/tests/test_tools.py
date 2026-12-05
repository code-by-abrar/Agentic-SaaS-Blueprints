"""Each tool against a real temporary database."""

import json

from app.tools import ToolExecutor


def diagnose(executor, problem_id="wheat-yellow-rust", confidence="high", crop="wheat", signs="yellow stripes"):
    return executor.run(
        "record_diagnosis",
        {"crop": crop, "problem_id": problem_id, "confidence": confidence, "observed_signs": signs},
    )


def test_crop_guide_lists_problems_with_signs(executor) -> None:
    outcome = executor.run("get_crop_guide", {"crop": "Wheat"})
    body = json.loads(outcome.content)
    assert body["crop"] == "wheat"
    ids = [p["problem_id"] for p in body["problems"]]
    assert ids == ["wheat-yellow-rust", "wheat-leaf-rust", "nitrogen-deficiency", "aphids"]
    assert all(p["signs"] and p["look_alikes"] for p in body["problems"])
    assert body["also_allowed"] == ["unknown", "no-problem-seen"]
    # The model sees signs to compare, but never the treatment text.
    assert "propiconazole" not in outcome.content


def test_crop_not_in_guide_lists_covered_crops(executor) -> None:
    outcome = executor.run("get_crop_guide", {"crop": "mango"})
    assert not outcome.is_error
    assert "not in the guide" in outcome.content and "wheat (Wheat)" in outcome.content


def test_confident_diagnosis_saves_a_case_with_treatment(executor, db, conversation) -> None:
    outcome = diagnose(executor)
    [card] = executor.cards
    assert card["status"] == "advised" and card["treatment"] and card["safety"]
    assert card["case_id"] in outcome.content and "Do not repeat the card" in outcome.content

    [case] = db.cases_for(conversation)
    assert case["id"] == card["case_id"]
    assert case["problem_id"] == "wheat-yellow-rust" and case["observed_signs"] == "yellow stripes"
    assert case["farmer_text"] == "wheat leaves turning yellow"
    assert case["card"]["treatment"] == card["treatment"]  # what the farmer saw is kept


def test_unsure_diagnosis_goes_to_the_expert_queue(executor, db) -> None:
    outcome = diagnose(executor, confidence="medium")
    assert "withheld until an expert confirms" in outcome.content
    [case] = db.list_cases("expert_review")
    assert case["card"]["treatment"] == []


def test_no_photo_in_the_conversation_caps_confidence(settings, db, guide) -> None:
    executor = ToolExecutor(db, guide, settings, db.create_conversation(), farmer_text="the leaves are yellow")
    outcome = diagnose(executor, confidence="high")
    assert "no photo" in outcome.content
    assert executor.cards[0]["confidence"] == "low" and executor.cards[0]["status"] == "expert_review"


def test_healthy_plant(executor) -> None:
    diagnose(executor, problem_id="no-problem-seen")
    assert executor.cards[0]["status"] == "advised" and executor.cards[0]["title"] == "No disease seen"


def test_unsure_healthy_goes_to_an_expert(executor) -> None:
    """'Looks healthy, but I can't really tell' must not reassure the farmer."""
    diagnose(executor, problem_id="no-problem-seen", confidence="low")
    assert executor.cards[0]["status"] == "expert_review"


def test_healthy_without_a_photo_is_not_trusted(settings, db, guide) -> None:
    executor = ToolExecutor(db, guide, settings, db.create_conversation())
    diagnose(executor, problem_id="no-problem-seen")
    assert executor.cards[0]["status"] == "expert_review"


def test_unknown_problem(executor) -> None:
    diagnose(executor, problem_id="unknown", confidence="medium")
    assert executor.cards[0]["status"] == "expert_review" and executor.cards[0]["problem_id"] == "unknown"


def test_general_problem_works_for_any_covered_crop(executor) -> None:
    diagnose(executor, problem_id="nitrogen-deficiency", crop="rice", confidence="medium")
    assert executor.cards[0]["crop"] == "rice" and executor.cards[0]["status"] == "advised"


def test_problem_from_another_crop_is_refused(executor, db, conversation) -> None:
    outcome = diagnose(executor, problem_id="rice-blast", crop="wheat")
    assert outcome.is_error and "not a wheat problem" in outcome.content
    assert db.cases_for(conversation) == []


def test_made_up_problem_id_is_refused(executor) -> None:
    outcome = diagnose(executor, problem_id="wheat-purple-plague")
    assert outcome.is_error and "Allowed:" in outcome.content and executor.cards == []


def test_crop_not_in_guide_cannot_be_diagnosed(executor) -> None:
    outcome = diagnose(executor, crop="mango", problem_id="unknown")
    assert outcome.is_error and executor.cards == []
    assert "Covered crops" in outcome.content and "request_expert" in outcome.content


def test_invalid_confidence_is_refused(executor) -> None:
    outcome = diagnose(executor, confidence="very high")
    assert outcome.is_error and executor.cards == []


def test_same_problem_twice_in_one_message_is_refused(executor) -> None:
    assert not diagnose(executor).is_error
    second = diagnose(executor)
    assert second.is_error and "already recorded" in second.content
    assert len(executor.cards) == 1


def test_at_most_three_diagnoses_per_message(executor) -> None:
    for problem_id in ("wheat-yellow-rust", "wheat-leaf-rust", "aphids"):
        assert not diagnose(executor, problem_id=problem_id, confidence="medium").is_error
    fourth = diagnose(executor, problem_id="nitrogen-deficiency")
    assert fourth.is_error and "at most 3" in fourth.content


def test_expert_request_is_created_once_per_conversation(executor, db, conversation) -> None:
    first = executor.run("request_expert", {"crop": "mango", "question": "Mango leaves are burning"})
    assert "created" in first.content
    [card] = executor.cards
    assert card["status"] == "expert_review" and card["crop"] == "mango"

    second = executor.run("request_expert", {"crop": "", "question": "please answer soon"})
    assert "already open" in second.content
    [case] = db.cases_for(conversation)
    assert case["kind"] == "expert_request" and "Mango leaves" in case["observed_signs"]


def test_unknown_tool_and_bad_arguments(executor) -> None:
    assert executor.run("spray_field", {}).is_error
    bad = executor.run("get_crop_guide", {"crop": "wheat", "season": "rabi"})
    assert bad.is_error and "Invalid input" in bad.content
