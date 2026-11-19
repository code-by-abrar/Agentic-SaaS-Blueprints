"""The profile is the only source of claims: validate it strictly and give every item an ID."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from app.profile import load_profile, normalize_url
from tests.fakes import PROFILE


def profile_with(**changes):
    data = copy.deepcopy(PROFILE)
    data.update(changes)
    return data


def test_sample_profile_gets_ids_for_skills_portfolio_and_avoid_list() -> None:
    profile = load_profile(PROFILE)
    assert profile.skill_ids()["K1"] == "React"
    assert profile.skill_ids()["K7"] == "Stripe payments"
    assert profile.portfolio_ids()["P1"].title == "Clinic booking dashboard"
    assert profile.avoid_ids() == {"A1": "WordPress themes", "A2": "crypto trading bots", "A3": "gambling sites"}
    assert profile.evidence_ids() == {f"K{i}" for i in range(1, 9)} | {"P1", "P2", "P3"}


def test_render_for_prompt_shows_every_id() -> None:
    text = load_profile(PROFILE).render_for_prompt()
    assert "[K1] React · [K2] TypeScript" in text
    assert "[P1] Clinic booking dashboard (React, Django, PostgreSQL)." in text
    assert "Link: https://portfolio.example.com/hina/clinic-booking" in text
    assert "[A1] WordPress themes" in text
    assert "Years of professional experience: 4" in text


def test_duplicate_and_blank_skills_are_cleaned() -> None:
    profile = load_profile(profile_with(skills=["React", " react ", "", "Django  REST"]))
    assert profile.skills == ["React", "Django REST"]


@pytest.mark.parametrize(
    "changes",
    [
        {"skills": []},
        {"skills": ["  "]},
        {"timezone": "EST"},  # an abbreviation, not a zone: it ignores daylight saving time
        {"timezone": "Mars/Olympus"},
        {"work_start": "9:00"},
        {"work_end": "24:00"},
        {"work_start": "10:00", "work_end": "10:00"},
        {"links": ["portfolio.example.com"]},
        {"explain_language": "fr"},
        {"years_experience": -1},
        {"hourly_floor_usd": -5},
        {"unknown_field": 1},
    ],
)
def test_invalid_profiles_are_rejected(changes) -> None:
    with pytest.raises(ValidationError):
        load_profile(profile_with(**changes))


def test_portfolio_links_must_be_web_links() -> None:
    data = profile_with()
    data["portfolio"][0]["link"] = "javascript:alert(1)"
    with pytest.raises(ValidationError):
        load_profile(data)


def test_known_links_include_profile_and_portfolio_links() -> None:
    links = load_profile(PROFILE).known_links()
    assert normalize_url("https://portfolio.example.com/hina") in links
    assert normalize_url("https://portfolio.example.com/hina/stock-tracker") in links
    assert len(links) == 4  # 2 profile links + 2 portfolio links (one item has none)


@pytest.mark.parametrize(
    "variant",
    ["http://portfolio.example.com/hina", "https://Portfolio.Example.com/hina/", "https://www.portfolio.example.com/hina"],
)
def test_normalize_url_ignores_scheme_case_trailing_slash_and_www(variant: str) -> None:
    assert normalize_url(variant) == normalize_url("https://portfolio.example.com/hina")


def test_normalize_url_keeps_the_path_case() -> None:
    assert normalize_url("https://example.com/Hina") != normalize_url("https://example.com/hina")
