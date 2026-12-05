"""The crop guide and the advice rules, as plain data and pure functions.

The split of work in this blueprint:

- The MODEL looks at the photo, compares it with the signs in the guide, and
  says which problem it is and how sure it is.
- The CODE decides what advice the farmer gets. Treatment text comes word for
  word from the guide; the model never writes a medicine name or a dose. Spray
  advice is held back, and the case goes to a human expert, when the model is
  not sure enough or when the guide says the problem always needs an expert.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

UNKNOWN = "unknown"
HEALTHY = "no-problem-seen"
CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}

# Shown under every card that contains spray advice. Fixed text, not model output.
SAFETY_RULES = [
    "Read the whole product label before spraying. Never increase the dose on your own.",
    "Wear gloves, a mask, long sleeves and shoes. Don't eat or drink while spraying.",
    "Don't spray in strong wind or just before rain.",
    "Don't harvest until the days written on the label (between spraying and harvest) have passed.",
    "Don't reuse empty containers. Keep chemicals away from children and animals.",
    "If you feel unwell after spraying, see a doctor at once and take the product container with you.",
]

HEALTHY_STEPS = [
    "No disease or pest was seen in the photo.",
    "Walk the field once a week, and send a new photo if anything changes.",
]

NOTES = {
    "unknown": "This problem doesn't clearly match our guide. An agriculture expert will look at the photo and reply.",
    "low": "The photo isn't clear enough to be sure. Don't spray anything until the expert replies.",
    "refer_always": "This problem needs an agriculture expert to confirm it. They will look at the photo and reply.",
    "chemical_held": "Spray advice will come after an expert confirms the problem. Until then, take the steps below.",
    "expert_request": "Your question has been sent to an agriculture expert. The answer will come in this chat.",
}


# A number followed by a unit ("200 ml", "2.5 kg", "1 bag"), or a per-area rate ("per acre").
# Doses must come from the product label and an expert, never from the model's own text.
# Some local units and words (bori, tola, fi, killa, kanal) are included because the
# model may reply in the farmer's own language.
_UNITS = r"(?:ml|cc|g|gm|gram|grams|kg|kilo|litre|liter|litres|liters|l|bori|bag|bags|packet|packets|tola)"
DOSE_PATTERN = re.compile(
    rf"\d+(?:[.,]\d+)?\s*{_UNITS}\b|\b(?:per|fi|fee)\s+(?:acre|killa|kanal|litre|liter)\b", re.IGNORECASE
)


def mentions_dose(text: str) -> bool:
    return DOSE_PATTERN.search(text) is not None


@dataclass(frozen=True)
class Crop:
    id: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class Problem:
    id: str
    crop: str
    kind: str
    name_en: str
    signs: tuple[str, ...]
    look_alikes: tuple[str, ...]
    first_steps: tuple[str, ...]
    treatment: tuple[str, ...]
    uses_chemicals: bool
    refer_always: bool
    urgent: bool

    @property
    def title(self) -> str:
        return self.name_en


@dataclass
class AdviceCard:
    """Exactly what the farmer sees under the agent's message."""

    status: str  # "advised" or "expert_review"
    crop: str
    problem_id: str
    title: str
    confidence: str
    urgent: bool = False
    first_steps: list[str] = field(default_factory=list)
    treatment: list[str] = field(default_factory=list)
    safety: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Guide:
    crops: dict[str, Crop]
    problems: dict[str, Problem]
    about: str = ""

    @classmethod
    def load(cls, path: Path) -> Guide:
        raw = json.loads(path.read_text(encoding="utf-8"))
        crops = {
            crop_id: Crop(crop_id, c["name"], tuple(a.lower() for a in c["aliases"]))
            for crop_id, c in raw["crops"].items()
        }
        problems: dict[str, Problem] = {}
        for p in raw["problems"]:
            if p["id"] in problems or p["id"] in (UNKNOWN, HEALTHY):
                raise ValueError(f"duplicate or reserved problem id {p['id']!r}")
            if p["crop"] != "any" and p["crop"] not in crops:
                raise ValueError(f"problem {p['id']!r} names unknown crop {p['crop']!r}")
            problems[p["id"]] = Problem(
                id=p["id"],
                crop=p["crop"],
                kind=p["kind"],
                name_en=p["name_en"],
                signs=tuple(p["signs"]),
                look_alikes=tuple(p.get("look_alikes", [])),
                first_steps=tuple(p["first_steps"]),
                treatment=tuple(p["treatment"]),
                uses_chemicals=bool(p["uses_chemicals"]),
                refer_always=bool(p["refer_always"]),
                urgent=bool(p.get("urgent", False)),
            )
        return cls(crops=crops, problems=problems, about=raw.get("about", ""))

    def resolve_crop(self, text: str) -> Crop | None:
        """'Wheat', 'my wheat crop', 'WHEAT' -> wheat. Matches whole words only."""
        words = set(re.findall(r"[a-z]+", text.lower()))
        for crop in self.crops.values():
            if crop.id in words or words.intersection(crop.aliases):
                return crop
        return None

    def problems_for(self, crop_id: str) -> list[Problem]:
        """Problems of this crop first, then the ones that can affect any crop."""
        own = [p for p in self.problems.values() if p.crop == crop_id]
        general = [p for p in self.problems.values() if p.crop == "any"]
        return own + general


def decide(
    *,
    crop: Crop,
    problem: Problem | None,
    confidence: str,
    has_photo: bool,
    chemical_min_confidence: str = "high",
) -> AdviceCard:
    """Turn the model's diagnosis into the advice the farmer is allowed to see.

    `problem` is None when the model said "unknown". HEALTHY is passed as a
    problem id string by the caller and handled before this function.
    """
    if confidence not in CONFIDENCE_RANK:
        raise ValueError(f"confidence must be one of {list(CONFIDENCE_RANK)}")
    if not has_photo:
        # A diagnosis from words alone is never better than a guess.
        confidence = "low"

    if problem is None:
        return AdviceCard(
            status="expert_review",
            crop=crop.id,
            problem_id=UNKNOWN,
            title="Could not identify the problem",
            confidence=confidence,
            note=NOTES["unknown"],
        )

    rank = CONFIDENCE_RANK[confidence]
    show_treatment = rank > CONFIDENCE_RANK["low"] and (
        not problem.uses_chemicals or rank >= CONFIDENCE_RANK[chemical_min_confidence]
    )
    if rank == CONFIDENCE_RANK["low"]:
        note = NOTES["low"]
    elif problem.refer_always:
        note = NOTES["refer_always"]
    elif not show_treatment:
        note = NOTES["chemical_held"]
    else:
        note = ""

    return AdviceCard(
        status="expert_review" if note else "advised",
        crop=crop.id,
        problem_id=problem.id,
        title=problem.title,
        confidence=confidence,
        urgent=problem.urgent,
        first_steps=list(problem.first_steps),
        treatment=list(problem.treatment) if show_treatment else [],
        safety=list(SAFETY_RULES) if show_treatment and problem.uses_chemicals else [],
        note=note,
    )


def healthy_card(crop: Crop, confidence: str) -> AdviceCard:
    return AdviceCard(
        status="advised",
        crop=crop.id,
        problem_id=HEALTHY,
        title="No disease seen",
        confidence=confidence,
        first_steps=list(HEALTHY_STEPS),
    )


def expert_request_card(crop_id: str) -> AdviceCard:
    return AdviceCard(
        status="expert_review",
        crop=crop_id,
        problem_id=UNKNOWN,
        title="Question for an expert",
        confidence="low",
        note=NOTES["expert_request"],
    )
