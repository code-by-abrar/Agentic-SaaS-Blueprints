"""The freelancer's own profile: the only source of truth about their skills and work.

The proposal writer may only claim what this profile supports. Every skill,
portfolio item and "won't take" rule gets a short ID (K1, P1, A1) so Claude can
cite it, and so code can check that each citation points to something real.
"""

from __future__ import annotations

import re
from datetime import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .config import EXPLAIN_LANGUAGES

HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
URL_RE = re.compile(r"^https?://[^\s<>\"']{3,300}$")


def parse_hhmm(value: str) -> time:
    if not HHMM_RE.match(value):
        raise ValueError(f"times must be HH:MM (24-hour), got {value!r}")
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def check_timezone(name: str) -> str:
    """An IANA time zone name such as Asia/Karachi or America/New_York."""
    if not name or "/" not in name and name != "UTC":
        raise ValueError(f"use a time zone name such as Asia/Karachi, got {name!r}")
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"unknown time zone {name!r}") from None
    return name


def normalize_url(url: str) -> str:
    """Compare links without caring about case in the host, a trailing slash or http vs https."""
    url = url.strip().rstrip("/")
    url = re.sub(r"^https?://", "", url, flags=re.IGNORECASE)
    host, _, path = url.partition("/")
    host = host.lower().removeprefix("www.")
    return f"{host}/{path}" if path else host


def _clean(text: str) -> str:
    return " ".join(text.split())


def _clean_list(items: list[str], *, max_chars: int, what: str) -> list[str]:
    """Trimmed, non-empty, no duplicates (ignoring case), each at most `max_chars`."""
    seen: dict[str, str] = {}
    for raw in items:
        item = _clean(raw)
        if not item:
            continue
        if len(item) > max_chars:
            raise ValueError(f"each {what} can be at most {max_chars} characters")
        seen.setdefault(item.casefold(), item)
    return list(seen.values())


class PortfolioItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(default="", max_length=600)
    skills: list[str] = Field(default_factory=list, max_length=15)
    link: str = Field(default="", max_length=300)

    @field_validator("title", "summary")
    @classmethod
    def _text(cls, value: str) -> str:
        return _clean(value)

    @field_validator("skills")
    @classmethod
    def _skills(cls, value: list[str]) -> list[str]:
        return _clean_list(value, max_chars=60, what="skill")

    @field_validator("link")
    @classmethod
    def _link(cls, value: str) -> str:
        value = value.strip()
        if value and not URL_RE.match(value):
            raise ValueError("links must start with http:// or https://")
        return value


class Profile(BaseModel):
    """What the freelancer tells us about themselves. Validated on every save."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    headline: str = Field(default="", max_length=200)
    years_experience: int = Field(ge=0, le=50)
    skills: list[str] = Field(min_length=1, max_length=40)
    # Money rules the fit score enforces in code (US dollars).
    hourly_floor_usd: float = Field(ge=0, le=1000, description="Lowest hourly rate you accept")
    min_fixed_usd: float = Field(ge=0, le=100_000, description="Smallest fixed-price budget you accept")
    # Working hours, for the overlap check. Night shifts are fine: 18:00 to 02:00 wraps past midnight.
    timezone: str = "Asia/Karachi"
    work_start: str = "10:00"
    work_end: str = "19:00"
    avoid: list[str] = Field(default_factory=list, max_length=20, description="Work you don't take")
    links: list[str] = Field(default_factory=list, max_length=10)
    portfolio: list[PortfolioItem] = Field(default_factory=list, max_length=20)
    explain_language: str = "en"

    @field_validator("name", "headline")
    @classmethod
    def _text(cls, value: str) -> str:
        return _clean(value)

    @field_validator("skills")
    @classmethod
    def _skills(cls, value: list[str]) -> list[str]:
        cleaned = _clean_list(value, max_chars=60, what="skill")
        if not cleaned:
            raise ValueError("add at least one skill")
        return cleaned

    @field_validator("avoid")
    @classmethod
    def _avoid(cls, value: list[str]) -> list[str]:
        return _clean_list(value, max_chars=80, what="'won't take' item")

    @field_validator("links")
    @classmethod
    def _links(cls, value: list[str]) -> list[str]:
        links = [v.strip() for v in value if v.strip()]
        for link in links:
            if not URL_RE.match(link):
                raise ValueError("links must start with http:// or https://")
        return links

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str) -> str:
        return check_timezone(value.strip())

    @field_validator("work_start", "work_end")
    @classmethod
    def _hhmm(cls, value: str) -> str:
        parse_hhmm(value.strip())
        return value.strip()

    @field_validator("explain_language")
    @classmethod
    def _language(cls, value: str) -> str:
        if value not in EXPLAIN_LANGUAGES:
            raise ValueError(f"explain_language must be one of {list(EXPLAIN_LANGUAGES)}")
        return value

    @model_validator(mode="after")
    def _hours(self) -> Profile:
        if self.work_start == self.work_end:
            raise ValueError("work_start and work_end can't be the same time")
        return self

    # ---------- IDs the model cites ----------

    def skill_ids(self) -> dict[str, str]:
        return {f"K{i}": skill for i, skill in enumerate(self.skills, start=1)}

    def portfolio_ids(self) -> dict[str, PortfolioItem]:
        return {f"P{i}": item for i, item in enumerate(self.portfolio, start=1)}

    def avoid_ids(self) -> dict[str, str]:
        return {f"A{i}": item for i, item in enumerate(self.avoid, start=1)}

    def evidence_ids(self) -> set[str]:
        return set(self.skill_ids()) | set(self.portfolio_ids())

    def known_links(self) -> set[str]:
        """Every link the freelancer gave us, normalized. A proposal may only use these."""
        links = list(self.links) + [p.link for p in self.portfolio if p.link]
        return {normalize_url(link) for link in links}

    def render_for_prompt(self) -> str:
        lines = [
            f"Name: {self.name}",
            f"Headline: {self.headline or '(none)'}",
            f"Years of professional experience: {self.years_experience}",
            "Skills: " + " · ".join(f"[{k}] {v}" for k, v in self.skill_ids().items()),
            "Portfolio:",
        ]
        if self.portfolio:
            for pid, item in self.portfolio_ids().items():
                skills = f" ({', '.join(item.skills)})" if item.skills else ""
                link = f" Link: {item.link}" if item.link else ""
                lines.append(f"[{pid}] {item.title}{skills}. {item.summary}{link}".rstrip())
        else:
            lines.append("(no portfolio items)")
        lines.append("Profile links: " + (", ".join(self.links) if self.links else "(none)"))
        avoid = self.avoid_ids()
        lines.append(
            "Work this freelancer does not take: "
            + (" · ".join(f"[{k}] {v}" for k, v in avoid.items()) if avoid else "(none listed)")
        )
        return "\n".join(lines)


def load_profile(data: dict[str, Any]) -> Profile:
    return Profile.model_validate(data)
