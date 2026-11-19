"""Tools the kisan agent can call, and the code that runs them.

The model's job: look at the photo, find the crop, compare what it sees with
the guide, and report a diagnosis with an honest confidence.
The code's job: decide what advice the farmer gets (guide.decide), keep every
case for the expert queue, and never let medicine names or doses come from
anywhere except the guide.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .config import CONFIDENCE_LEVELS, Settings
from .db import Database
from .guide import HEALTHY, UNKNOWN, AdviceCard, Guide, decide, expert_request_card, healthy_card

MAX_DIAGNOSES_PER_MESSAGE = 3

# `strict: True` makes the API guarantee that every tool input matches its schema.
TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "get_crop_guide",
        "description": (
            "Get the vetted guide entries for one crop: every problem the service can diagnose for it, with "
            "the visible signs of each and the look-alikes to rule out. Call this before record_diagnosis. "
            "If the crop is not covered, the result lists the crops that are."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "crop": {"type": "string", "description": "Crop name in English or as the farmer wrote it, e.g. 'gandum'"}
            },
            "required": ["crop"],
            "additionalProperties": False,
        },
    },
    {
        "name": "record_diagnosis",
        "description": (
            "Record what you see in the farmer's photo. The system turns it into the advice card the farmer "
            "sees: first steps, and treatment only when the rules allow it. Low confidence, or problems that "
            "need an expert, go to a human agriculture expert automatically. Use problem_id 'unknown' when no "
            "guide entry fits well, and 'no-problem-seen' when the plant looks healthy."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "crop": {"type": "string", "description": "Crop id from get_crop_guide, e.g. 'wheat'"},
                "problem_id": {
                    "type": "string",
                    "description": "A problem id from get_crop_guide, or 'unknown', or 'no-problem-seen'",
                },
                "confidence": {
                    "type": "string",
                    "enum": list(CONFIDENCE_LEVELS),
                    "description": (
                        "high: signs clearly match and look-alikes are ruled out. medium: matches but a look-alike "
                        "can't be ruled out from this photo. low: unclear photo, guessing, or no photo."
                    ),
                },
                "observed_signs": {
                    "type": "string",
                    "description": "What you actually see in the photo, in one or two short English sentences",
                },
            },
            "required": ["crop", "problem_id", "confidence", "observed_signs"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_expert",
        "description": (
            "Send the conversation and its photos to a human agriculture expert. Use when the farmer asks for a "
            "person, when the crop is not in the guide, or when you can't help after a better photo. The expert's "
            "answer appears in this chat later."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "crop": {"type": "string", "description": "Crop name if known, else empty"},
                "question": {"type": "string", "description": "The farmer's question for the expert, in one or two sentences"},
            },
            "required": ["crop", "question"],
            "additionalProperties": False,
        },
    },
]


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool = False


@dataclass
class ToolExecutor:
    """Runs tool calls for one farmer message and remembers the cards it produced."""

    db: Database
    guide: Guide
    settings: Settings
    conversation_id: str
    farmer_text: str = ""
    cards: list[dict[str, Any]] = field(default_factory=list)
    _diagnosed: set[str] = field(default_factory=set)

    def run(self, name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return ToolOutcome(f"Unknown tool: {name}", is_error=True)
        try:
            return handler(**tool_input)
        except (TypeError, ValueError) as exc:
            # Bad input: tell the model what went wrong so it can retry or ask the farmer.
            return ToolOutcome(f"Invalid input for {name}: {exc}", is_error=True)

    def _supported(self) -> str:
        return ", ".join(f"{c.id} ({c.name_ur})" for c in self.guide.crops.values())

    def _save(self, card: AdviceCard, *, kind: str, observed_signs: str = "") -> dict[str, Any]:
        case_id = self.db.create_case(
            conversation_id=self.conversation_id,
            kind=kind,
            crop=card.crop,
            problem_id=card.problem_id,
            confidence=card.confidence,
            status=card.status,
            card=card.to_dict(),
            observed_signs=observed_signs[:500],
            farmer_text=self.farmer_text[:2000],
        )
        saved = {**card.to_dict(), "case_id": case_id}
        self.cards.append(saved)
        return saved

    # ---------- tools ----------

    def _tool_get_crop_guide(self, crop: str) -> ToolOutcome:
        found = self.guide.resolve_crop(crop)
        if found is None:
            return ToolOutcome(
                f"{crop!r} is not in the guide. Covered crops: {self._supported()}. For other crops, tell the "
                "farmer and offer request_expert."
            )
        return ToolOutcome(
            json.dumps(
                {
                    "crop": found.id,
                    "crop_name_ur": found.name_ur,
                    "problems": [
                        {
                            "problem_id": p.id,
                            "name": p.title,
                            "kind": p.kind,
                            "signs": list(p.signs),
                            "look_alikes": list(p.look_alikes),
                        }
                        for p in self.guide.problems_for(found.id)
                    ],
                    "also_allowed": [UNKNOWN, HEALTHY],
                },
                ensure_ascii=False,
            )
        )

    def _tool_record_diagnosis(self, crop: str, problem_id: str, confidence: str, observed_signs: str) -> ToolOutcome:
        found = self.guide.resolve_crop(crop)
        if found is None:
            raise ValueError(
                f"crop {crop!r} is not in the guide. Covered crops: {self._supported()}. "
                "For other crops use request_expert."
            )
        if confidence not in CONFIDENCE_LEVELS:
            raise ValueError(f"confidence must be one of {list(CONFIDENCE_LEVELS)}")
        problem_id = problem_id.strip().lower()
        if len(self._diagnosed) >= MAX_DIAGNOSES_PER_MESSAGE:
            raise ValueError(f"at most {MAX_DIAGNOSES_PER_MESSAGE} diagnoses per message")
        if problem_id in self._diagnosed:
            raise ValueError(f"{problem_id} was already recorded for this message")

        has_photo = self.db.count_photos(self.conversation_id) > 0
        if problem_id == HEALTHY and has_photo and confidence != "low":
            card = healthy_card(found, confidence)
        elif problem_id in (UNKNOWN, HEALTHY):
            card = decide(crop=found, problem=None, confidence=confidence, has_photo=has_photo)
        else:
            problem = self.guide.problems.get(problem_id)
            if problem is None or problem.crop not in (found.id, "any"):
                allowed = [p.id for p in self.guide.problems_for(found.id)] + [UNKNOWN, HEALTHY]
                raise ValueError(f"{problem_id!r} is not a {found.id} problem in the guide. Allowed: {allowed}")
            card = decide(
                crop=found,
                problem=problem,
                confidence=confidence,
                has_photo=has_photo,
                chemical_min_confidence=self.settings.chemical_min_confidence,
            )

        self._diagnosed.add(problem_id)
        saved = self._save(card, kind="diagnosis", observed_signs=observed_signs)
        shown = {
            "case_id": saved["case_id"],
            "status": saved["status"],
            "title": saved["title"],
            "first_steps": saved["first_steps"],
            "treatment": saved["treatment"] or "withheld until an expert confirms",
            "safety_rules_shown": bool(saved["safety"]),
            "note": saved["note"],
        }
        if not has_photo:
            shown["why_low"] = "There is no photo in this conversation, so confidence was set to low."
        return ToolOutcome(
            "Saved. The farmer now sees this advice card under your reply: "
            + json.dumps(shown, ensure_ascii=False)
            + " In your reply, name the problem simply and say what to do first. Do not repeat the card, and do "
            "not add any medicine, product, dose or schedule that is not in it."
        )

    def _tool_request_expert(self, crop: str, question: str) -> ToolOutcome:
        existing = self.db.open_expert_request(self.conversation_id)
        if existing:
            return ToolOutcome(
                f"An expert request is already open for this conversation ({existing['id']}). Tell the farmer the "
                "expert will answer in this chat."
            )
        found = self.guide.resolve_crop(crop) if crop.strip() else None
        crop_id = found.id if found else (crop.strip()[:40] or "unknown")
        card = expert_request_card(crop_id)
        saved = self._save(card, kind="expert_request", observed_signs=f"Question: {question.strip()[:400]}")
        return ToolOutcome(
            f"Expert request {saved['case_id']} created. The farmer sees a card saying the answer will come in "
            "this chat. Until then, give only general, safe advice and no spray advice."
        )
