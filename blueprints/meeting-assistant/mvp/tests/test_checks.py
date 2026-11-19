from datetime import date

import pytest

from app.checks import (
    FLAG_MESSAGES,
    check_notes,
    check_quote,
    parse_review_date,
    resolve_due,
    resolve_owner,
)
from app.transcript import Segment, parse_transcript
from tests.fakes import VTT, good_notes, item

MEETING = date(2026, 11, 23)


def by_id(*texts: str) -> dict[str, Segment]:
    return {f"S{i}": Segment(f"S{i}", None, None, "", t) for i, t in enumerate(texts, 1)}


SEGMENTS = by_id(
    "Okay, let's start.",
    "I'll send the revised quote to the supplier by Friday.",
    "Thanks. Anything else?",
    "We still need someone to check the courier.",
)


# ---------- quotes ----------

def test_exact_quote_passes() -> None:
    result = check_quote("send the revised quote to the supplier", ["S2"], SEGMENTS)
    assert result.ok and result.segments == ("S2",)


def test_case_punctuation_curly_quotes_and_dashes_are_ignored() -> None:
    assert check_quote("I’ll SEND the revised quote — to the supplier!", ["S2"], SEGMENTS).ok


def test_ellipsis_may_skip_words_but_order_matters() -> None:
    assert check_quote("I'll send ... by Friday", ["S2"], SEGMENTS).ok
    assert check_quote("I'll send… by Friday", ["S2"], SEGMENTS).ok
    assert not check_quote("by Friday ... I'll send", ["S2"], SEGMENTS).ok


def test_quote_must_match_whole_words() -> None:
    assert check_quote("send the revised quote to the sup", ["S2"], SEGMENTS).reason == "quote_not_found"


def test_quote_in_a_neighbouring_segment_is_accepted_and_the_citation_corrected() -> None:
    result = check_quote("send the revised quote to the supplier", ["S3"], SEGMENTS)
    assert result.ok
    assert result.segments == ("S2", "S3", "S4")


def test_quote_far_from_the_cited_segment_fails() -> None:
    result = check_quote("someone to check the courier", ["S1"], SEGMENTS)
    assert (result.ok, result.reason, result.segments) == (False, "quote_not_found", ("S1",))


def test_invented_quote_fails() -> None:
    assert check_quote("I approved a twenty percent increase", ["S2"], SEGMENTS).reason == "quote_not_found"


def test_segment_ids_are_cleaned_and_unknown_ones_ignored() -> None:
    assert check_quote("send the revised quote", [" s2 ", "S99"], SEGMENTS).segments == ("S2",)
    assert check_quote("send the revised quote", ["S99"], SEGMENTS).reason == "unknown_segment"
    assert check_quote("send the revised quote", [], SEGMENTS).reason == "no_segments"


def test_very_short_quotes_cannot_be_checked() -> None:
    assert check_quote("by Friday", ["S2"], SEGMENTS).reason == "quote_too_short"


def test_urdu_script_quotes_are_checked() -> None:
    segments = by_id("میں کل شام تک رپورٹ بھیج دوں گی۔")
    assert check_quote("کل شام تک رپورٹ بھیج", ["S1"], segments).ok
    assert not check_quote("آج صبح رپورٹ بھیج دی", ["S1"], segments).ok


# ---------- owners ----------

PEOPLE = ["Ayesha Khan", "Bilal Raza", "Sara Malik"]


@pytest.mark.parametrize(
    ("proposed", "expected"),
    [
        ("bilal raza", ("Bilal Raza", "")),
        ("Bilal", ("Bilal Raza", "")),
        ("Kamran", ("", "owner_unknown")),
        ("team", ("", "owner_group")),
        ("Everyone", ("", "owner_group")),
        ("Sara and Bilal", ("", "owner_group")),
        ("Sara, Bilal", ("", "owner_group")),
        ("", ("", "no_owner")),
        ("TBD", ("", "no_owner")),
    ],
)
def test_owner_must_be_one_known_person(proposed, expected) -> None:
    owner = resolve_owner(proposed, PEOPLE, "any text")
    assert (owner.name, owner.flag) == expected


def test_ambiguous_first_name_is_cleared() -> None:
    owner = resolve_owner("Sara", ["Sara Malik", "Sara Khan"], "")
    assert (owner.name, owner.flag) == ("", "owner_ambiguous")


def test_without_known_people_the_owner_must_be_named_in_the_cited_text() -> None:
    assert resolve_owner("Kamran", [], "Kamran will send the invoice").name == "Kamran"
    owner = resolve_owner("Kamran", [], "Someone will send the invoice")
    assert (owner.name, owner.flag) == ("", "owner_not_in_transcript")


# ---------- due dates ----------

@pytest.mark.parametrize(
    ("proposed", "meeting", "expected"),
    [
        ("2026-11-26", MEETING, ("2026-11-26", "")),
        ("2026-11-23", MEETING, ("2026-11-23", "")),
        ("", MEETING, ("", "")),
        ("2026-11-26", None, ("", "due_date_no_meeting_date")),
        ("next Friday", MEETING, ("", "due_date_invalid")),
        ("2026-02-30", MEETING, ("", "due_date_invalid")),
        ("20261126", MEETING, ("", "due_date_invalid")),
        ("2026-11-20", MEETING, ("", "due_date_before_meeting")),
        ("2028-01-01", MEETING, ("", "due_date_too_far")),
    ],
)
def test_due_dates(proposed, meeting, expected) -> None:
    assert resolve_due(proposed, meeting) == expected


def test_review_dates() -> None:
    assert parse_review_date(" 2026-12-08 ") == "2026-12-08"
    assert parse_review_date("") == ""
    for bad in ("08/12/2026", "2026-13-01", "tomorrow"):
        with pytest.raises(ValueError):
            parse_review_date(bad)


def test_every_flag_has_a_message() -> None:
    flags = {"no_segments", "unknown_segment", "quote_too_short", "quote_not_found", "no_owner", "owner_group",
             "owner_unknown", "owner_ambiguous", "owner_not_in_transcript", "due_date_invalid",
             "due_date_before_meeting", "due_date_too_far", "due_date_no_meeting_date", "added_by_reviewer"}
    assert flags <= set(FLAG_MESSAGES)


# ---------- whole notes ----------

def check(raw, **kwargs):
    segments = parse_transcript("sync.vtt", VTT.encode())
    options = {"known_people": PEOPLE, "meeting_date": MEETING, "max_action_items": 25, "fallback_title": "sync"}
    options.update(kwargs)
    return check_notes(raw, segments, **options)


def test_good_notes_pass_unchanged() -> None:
    notes = check(good_notes())
    [action] = notes.action_items
    assert action["owner"] == "Bilal Raza"
    assert action["due_date"] == "2026-11-26"
    assert action["quote_checked"] is True and action["flags"] == []
    assert action["ai_proposal"]["owner"] == "Bilal"  # the original proposal is kept
    assert notes.decisions[0]["quote_checked"] is True
    assert notes.warnings == []


def test_failed_checks_become_flags_and_a_warning() -> None:
    raw = good_notes(
        action_items=[item(owner="Kamran", due_date="2026-11-01", quote="I approved a price increase today")],
        decisions=[{"decision": "Raise prices", "segments": ["S9"], "quote": "we raise prices"}],
    )
    notes = check(raw)
    [action] = notes.action_items
    assert action["flags"] == ["quote_not_found", "owner_unknown", "due_date_before_meeting"]
    assert action["owner"] == "" and action["due_date"] == ""
    assert notes.decisions[0]["flags"] == ["unknown_segment"]
    assert "2 decision(s) or action item(s)" in notes.warnings[0]


def test_action_items_are_capped_with_a_warning_and_blank_ones_dropped() -> None:
    raw = good_notes(action_items=[item(task="  ")] + [item(task=f"Task {n}") for n in range(5)])
    notes = check(raw, max_action_items=3)
    assert [a["task"] for a in notes.action_items] == ["Task 0", "Task 1", "Task 2"]
    assert "only the first 3" in notes.warnings[0]


def test_unknown_segments_are_dropped_from_topics_and_questions() -> None:
    raw = good_notes(
        topics=[{"title": "Launch", "summary": "s", "segments": ["S1", "S42"]}],
        open_questions=[{"question": "Free delivery?", "segments": ["s3", "S0"]}],
    )
    notes = check(raw)
    assert notes.topics[0]["segments"] == ["S1"]
    assert notes.open_questions[0]["segments"] == ["S3"]


def test_empty_title_falls_back() -> None:
    assert check(good_notes(title="  "), fallback_title="Weekly sync").title == "Weekly sync"
