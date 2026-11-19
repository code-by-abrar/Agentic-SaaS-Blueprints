"""The crop guide and the advice rules (pure functions, no database, no model)."""

import json

import pytest

from app.guide import HEALTHY, SAFETY_RULES, UNKNOWN, Guide, decide, healthy_card, mentions_dose


def test_guide_file_is_complete(guide) -> None:
    assert guide.about and "NOT been reviewed" in guide.about
    assert len(guide.crops) == 6 and len(guide.problems) == 11
    for problem in guide.problems.values():
        assert problem.signs and problem.first_steps and problem.treatment, problem.id
        assert problem.crop == "any" or problem.crop in guide.crops


def test_guide_has_no_doses(guide) -> None:
    """Doses belong on the product label, never in advice text."""
    for problem in guide.problems.values():
        for line in problem.treatment + problem.first_steps:
            assert not mentions_dose(line), (problem.id, line)
            assert "%" not in line and "/acre" not in line, (problem.id, line)
    for line in SAFETY_RULES:
        assert not mentions_dose(line)


@pytest.mark.parametrize(
    "reply",
    [
        "200 ml fi acre spray karein",
        "2.5 kg urea dalein",
        "1 bori DAP",
        "Ek packet ko 100 litre pani mein milayen",
        "Propiconazole 250ml per acre",
        "Dawai 15 g fi tanki",
    ],
)
def test_dose_detector_catches_doses(reply) -> None:
    assert mentions_dose(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Ye peeli kungi hai. Neeche diye gaye qadam dekhein.",
        "3 din baad dobara photo bhejein.",
        "Khet ka 20 hissa dekh lein, 2 photos aur bhejein.",
        "Case K-1A2B3C expert ko bhej diya.",
        "Gandum ki fasal 2026 mein",
    ],
)
def test_dose_detector_ignores_normal_replies(reply) -> None:
    assert not mentions_dose(reply)


@pytest.mark.parametrize(
    ("text", "crop_id"),
    [
        ("wheat", "wheat"),
        ("Gandum", "wheat"),
        ("gandum ki fasal", "wheat"),
        ("Kinnow", "citrus"),
        ("aalu", "potato"),
        ("dhaan / munji", "rice"),
        ("phutti", "cotton"),
    ],
)
def test_crop_names_in_urdu_and_english(guide, text, crop_id) -> None:
    assert guide.resolve_crop(text).id == crop_id


@pytest.mark.parametrize("text", ["mango", "aam", "", "gandumm"])
def test_unknown_crops(guide, text) -> None:
    assert guide.resolve_crop(text) is None


def test_problems_for_a_crop_include_general_problems_last(guide) -> None:
    ids = [p.id for p in guide.problems_for("wheat")]
    assert ids[:2] == ["wheat-yellow-rust", "wheat-leaf-rust"]
    assert ids[-2:] == ["nitrogen-deficiency", "aphids"]
    assert "rice-blast" not in ids


def test_duplicate_or_reserved_ids_are_rejected(tmp_path, settings) -> None:
    raw = json.loads(settings.guide_path.read_text(encoding="utf-8"))
    raw["problems"].append(dict(raw["problems"][0], id=UNKNOWN))
    path = tmp_path / "guide.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="reserved"):
        Guide.load(path)


# ---------- decide(): what the farmer is allowed to see ----------


def card(guide, problem_id, confidence, has_photo=True, minimum="high"):
    problem = guide.problems[problem_id]
    crop = guide.crops["wheat" if problem.crop == "any" else problem.crop]
    return decide(crop=crop, problem=problem, confidence=confidence, has_photo=has_photo, chemical_min_confidence=minimum)


def test_high_confidence_spray_problem_gets_treatment_and_safety_rules(guide) -> None:
    result = card(guide, "wheat-yellow-rust", "high")
    assert result.status == "advised"
    assert result.treatment and result.safety == SAFETY_RULES
    assert result.urgent and result.note == ""


def test_medium_confidence_holds_spray_advice_for_an_expert(guide) -> None:
    result = card(guide, "wheat-yellow-rust", "medium")
    assert result.status == "expert_review"
    assert result.treatment == [] and result.safety == []
    assert result.first_steps  # safe first steps are still shown
    assert "tasdeeq" in result.note


def test_medium_is_enough_when_the_threshold_is_lowered(guide) -> None:
    result = card(guide, "wheat-yellow-rust", "medium", minimum="medium")
    assert result.status == "advised" and result.treatment


def test_medium_confidence_non_chemical_advice_is_shown(guide) -> None:
    result = card(guide, "nitrogen-deficiency", "medium")
    assert result.status == "advised" and result.treatment and result.safety == []


def test_low_confidence_always_goes_to_an_expert(guide) -> None:
    for problem_id in ("wheat-yellow-rust", "nitrogen-deficiency"):
        result = card(guide, problem_id, "low")
        assert result.status == "expert_review" and result.treatment == []
        assert "spray na karein" in result.note


def test_refer_always_problems_go_to_an_expert_even_at_high_confidence(guide) -> None:
    result = card(guide, "cotton-leaf-curl-virus", "high")
    assert result.status == "expert_review"
    assert result.treatment  # non-chemical advice ("no spray cures a virus") is still useful
    assert result.safety == []


def test_no_photo_means_low_confidence(guide) -> None:
    result = card(guide, "wheat-yellow-rust", "high", has_photo=False)
    assert result.confidence == "low" and result.status == "expert_review" and result.treatment == []


def test_unknown_problem_goes_to_an_expert(guide) -> None:
    result = decide(crop=guide.crops["rice"], problem=None, confidence="medium", has_photo=True)
    assert result.status == "expert_review" and result.problem_id == UNKNOWN
    assert result.first_steps == [] and result.treatment == []


def test_healthy_card(guide) -> None:
    result = healthy_card(guide.crops["tomato"], "high")
    assert result.status == "advised" and result.problem_id == HEALTHY and result.treatment == []


def test_invalid_confidence(guide) -> None:
    with pytest.raises(ValueError):
        card(guide, "wheat-yellow-rust", "certain")
