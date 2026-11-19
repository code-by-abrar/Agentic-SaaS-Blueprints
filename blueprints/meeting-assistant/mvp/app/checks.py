"""Checks that code runs on what the model proposed, before a person sees it.

The model proposes, code checks, a person decides:

- Evidence: every decision and action item must cite transcript segments and
  quote them. Code checks that the segments exist and the quote is really in them.
- Owners: an owner must be one person from the attendee list or the speaker
  labels. Without either, the name must at least appear in the cited segments.
  Groups ("team", "everyone") are not owners.
- Due dates: a real calendar date, not before the meeting, not more than a year after it.

Nothing here deletes an item. A failed check clears the doubtful field and adds
a flag that the review screen shows, so the reviewer sees what the AI suggested
and why it was not trusted.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .transcript import Segment

MIN_QUOTE_WORDS = 3
MAX_DUE_DAYS = 366
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

NO_OWNER = frozenset({"", "unassigned", "unknown", "none", "n/a", "na", "tbd", "nobody", "no one", "-"})
GROUP_OWNERS = frozenset(
    {"team", "the team", "everyone", "everybody", "all", "all of us", "we", "us", "group", "sab", "sab log", "hum"}
)

FLAG_MESSAGES: dict[str, str] = {
    "no_segments": "The AI didn't say where in the transcript this comes from.",
    "unknown_segment": "The AI pointed to transcript segments that don't exist.",
    "quote_too_short": "The supporting quote is too short to check.",
    "quote_not_found": "The supporting quote isn't in the transcript. Check this one carefully.",
    "no_owner": "Nobody was named as the owner.",
    "owner_group": "A group was suggested as the owner. An action item needs one person.",
    "owner_unknown": "The suggested owner isn't an attendee or a speaker, so it was cleared.",
    "owner_ambiguous": "The suggested owner matches more than one attendee, so it was cleared.",
    "owner_not_in_transcript": "The suggested owner isn't named in the cited part of the transcript, so it was cleared.",
    "due_date_invalid": "The suggested due date wasn't a real date, so it was cleared.",
    "due_date_before_meeting": "The suggested due date was before the meeting, so it was cleared.",
    "due_date_too_far": "The suggested due date was more than a year after the meeting, so it was cleared.",
    "due_date_no_meeting_date": "No meeting date was given, so the deadline wasn't turned into a date.",
    "added_by_reviewer": "Added by a reviewer; the AI missed it.",
}

_QUOTE_CHARS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
_NON_WORD_RE = re.compile(r"[^\w\s]")
_ELLIPSIS_RE = re.compile(r"\.\.\.|…")


def normalize(text: str) -> str:
    """Lowercase words only: no punctuation, curly quotes or extra spaces. Works for Urdu script too."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTE_CHARS).casefold()
    text = text.replace("'", "")  # "don't" and "dont" match
    text = _NON_WORD_RE.sub(" ", text)
    return " ".join(text.split())


# ---------- evidence ----------

@dataclass(frozen=True)
class Evidence:
    ok: bool
    reason: str = ""  # a FLAG_MESSAGES key when not ok
    segments: tuple[str, ...] = ()  # existing segment IDs, corrected if the quote was in a neighbour


def known_segments(ids: list[str], segments: dict[str, Segment]) -> list[str]:
    """The cited IDs that exist, cleaned up ('s12 ' -> 'S12'), without duplicates, in transcript order."""
    wanted = {i.strip().upper() for i in ids if i.strip()}
    return [sid for sid in segments if sid in wanted]


def _contains_in_order(haystack: str, parts: list[str]) -> bool:
    padded = f" {haystack} "
    position = 0
    for part in parts:
        found = padded.find(f" {part} ", position)
        if found < 0:
            return False
        position = found + len(part) + 1
    return True


def check_quote(quote: str, segment_ids: list[str], segments: dict[str, Segment]) -> Evidence:
    """Is `quote` really in the cited segments?

    Matching ignores case, punctuation and spacing, and an ellipsis may skip words.
    The model often cites the segment next to the right one, so if the quote isn't
    in the cited segments, the segments just before and after are checked too.
    """
    if not any(i.strip() for i in segment_ids):
        return Evidence(False, "no_segments")
    cited = known_segments(segment_ids, segments)
    if not cited:
        return Evidence(False, "unknown_segment")

    parts = [p for p in (normalize(piece) for piece in _ELLIPSIS_RE.split(quote)) if p]
    if sum(len(p.split()) for p in parts) < MIN_QUOTE_WORDS:
        return Evidence(False, "quote_too_short", tuple(cited))

    order = list(segments)

    def text_of(ids: list[str]) -> str:
        return normalize(" ".join(segments[i].text for i in ids))

    if _contains_in_order(text_of(cited), parts):
        return Evidence(True, "", tuple(cited))

    positions = [order.index(i) for i in cited]
    window = order[max(0, min(positions) - 1): max(positions) + 2]
    if _contains_in_order(text_of(window), parts):
        return Evidence(True, "", tuple(window))
    return Evidence(False, "quote_not_found", tuple(cited))


# ---------- owners ----------

@dataclass(frozen=True)
class Owner:
    name: str  # "" = unassigned
    flag: str = ""


def match_person(name: str, people: list[str]) -> str | None:
    """Exact match (any case), else a unique first-name match in either direction ('Sara' <-> 'Sara Malik')."""
    wanted = name.casefold()
    exact = [p for p in people if p.casefold() == wanted]
    if exact:
        return exact[0]
    first = wanted.split()[0]
    by_first = [p for p in people if p.split() and p.split()[0].casefold() == first]
    return by_first[0] if len(by_first) == 1 else None


def resolve_owner(proposed: str, known_people: list[str], cited_text: str) -> Owner:
    name = " ".join(proposed.split())
    key = name.casefold()
    if key in NO_OWNER:
        return Owner("", "no_owner")
    if key in GROUP_OWNERS or " and " in key or "," in key or "&" in key or "/" in key:
        return Owner("", "owner_group")
    if known_people:
        match = match_person(name, known_people)
        if match:
            return Owner(match)
        first = key.split()[0]
        same_first = [p for p in known_people if p.split() and p.split()[0].casefold() == first]
        return Owner("", "owner_ambiguous" if len(same_first) > 1 else "owner_unknown")
    if f" {normalize(name)} " in f" {normalize(cited_text)} ":
        return Owner(name)
    return Owner("", "owner_not_in_transcript")


# ---------- due dates ----------

def resolve_due(proposed: str, meeting_date: date | None) -> tuple[str, str]:
    """(YYYY-MM-DD or "", flag or "")."""
    proposed = proposed.strip()
    if not proposed:
        return "", ""
    if meeting_date is None:
        return "", "due_date_no_meeting_date"
    if not DATE_RE.match(proposed):
        return "", "due_date_invalid"
    try:
        due = date.fromisoformat(proposed)
    except ValueError:
        return "", "due_date_invalid"
    if due < meeting_date:
        return "", "due_date_before_meeting"
    if due > meeting_date + timedelta(days=MAX_DUE_DAYS):
        return "", "due_date_too_far"
    return due.isoformat(), ""


def parse_review_date(value: str) -> str:
    """A due date typed by a reviewer: empty or YYYY-MM-DD. Raises ValueError otherwise."""
    value = value.strip()
    if not value:
        return ""
    if not DATE_RE.match(value):
        raise ValueError("Due date must be YYYY-MM-DD.")
    return date.fromisoformat(value).isoformat()


# ---------- whole notes ----------

@dataclass
class CheckedNotes:
    title: str
    summary: str
    topics: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    action_items: list[dict[str, Any]]
    open_questions: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)

    def summary_dict(self) -> dict[str, Any]:
        """Everything except the action items, which are stored as their own rows."""
        return {
            "title": self.title,
            "summary": self.summary,
            "topics": self.topics,
            "decisions": self.decisions,
            "open_questions": self.open_questions,
        }


def check_action_item(
    item: dict[str, Any], segments: dict[str, Segment], known_people: list[str], meeting_date: date | None
) -> dict[str, Any]:
    evidence = check_quote(item["quote"], item["segments"], segments)
    flags = [] if evidence.ok else [evidence.reason]
    cited_text = " ".join(segments[i].text for i in evidence.segments)
    owner = resolve_owner(item["owner"], known_people, cited_text)
    if owner.flag:
        flags.append(owner.flag)
    due_date, due_flag = resolve_due(item["due_date"], meeting_date)
    if due_flag:
        flags.append(due_flag)
    return {
        "task": " ".join(item["task"].split()),
        "owner": owner.name,
        "due_date": due_date,
        "due_text": " ".join(item["due_text"].split()),
        "segments": list(evidence.segments),
        "quote": item["quote"].strip(),
        "quote_checked": evidence.ok,
        "flags": flags,
        # Exactly what the model proposed, kept unchanged for the reviewer and for evals.
        "ai_proposal": dict(item),
    }


def check_notes(
    raw: dict[str, Any],
    segments: list[Segment],
    *,
    known_people: list[str],
    meeting_date: date | None,
    max_action_items: int,
    fallback_title: str,
) -> CheckedNotes:
    by_id = {seg.id: seg for seg in segments}
    warnings: list[str] = []

    items = [i for i in raw["action_items"] if i["task"].strip()]
    if len(items) > max_action_items:
        warnings.append(
            f"The AI proposed {len(items)} action items; only the first {max_action_items} are shown "
            "(MEETING_MAX_ACTION_ITEMS)."
        )
        items = items[:max_action_items]
    action_items = [check_action_item(i, by_id, known_people, meeting_date) for i in items]

    decisions = []
    for d in raw["decisions"]:
        if not d["decision"].strip():
            continue
        evidence = check_quote(d["quote"], d["segments"], by_id)
        decisions.append(
            {
                "decision": " ".join(d["decision"].split()),
                "segments": list(evidence.segments),
                "quote": d["quote"].strip(),
                "quote_checked": evidence.ok,
                "flags": [] if evidence.ok else [evidence.reason],
            }
        )

    topics = [
        {"title": t["title"].strip(), "summary": t["summary"].strip(), "segments": known_segments(t["segments"], by_id)}
        for t in raw["topics"]
        if t["title"].strip()
    ]
    open_questions = [
        {"question": q["question"].strip(), "segments": known_segments(q["segments"], by_id)}
        for q in raw["open_questions"]
        if q["question"].strip()
    ]

    unverified = sum(1 for i in action_items if not i["quote_checked"]) + sum(
        1 for d in decisions if not d["quote_checked"]
    )
    if unverified:
        warnings.append(
            f"{unverified} decision(s) or action item(s) have a quote that couldn't be found in the transcript. "
            "They are marked; check them before accepting."
        )

    return CheckedNotes(
        title=" ".join(raw["title"].split()) or fallback_title,
        summary=raw["summary"].strip(),
        topics=topics,
        decisions=decisions,
        action_items=action_items,
        open_questions=open_questions,
        warnings=warnings,
    )
