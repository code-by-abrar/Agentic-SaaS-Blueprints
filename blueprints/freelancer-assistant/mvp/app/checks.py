"""Code checks on Claude's analysis. Nothing the model says moves the score until code has verified it.

    check_analysis()   quotes are in the post, evidence IDs exist in the profile, budget numbers
                       appear in their quote; then money, hours and deal-breakers are scored in code
    detect_red_flags() regular expressions for scam signs, run on every post whatever the model says
    check_proposal()   invented links, overstated years, placeholders, missing required phrases,
                       length; run on the AI draft and again on every edit

The fit score answers one question for one person: "is this job worth MY time?"
It never ranks people for an employer.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

from .hours import next_weekday, overlap_hours, window_hours
from .profile import Profile, check_timezone, normalize_url, parse_hhmm

# Points per part of the fit score (total 100). Unknown or unverified facts get
# half points: no reward and no penalty for what the post doesn't say.
SKILL_POINTS = 50
BUDGET_POINTS = 25
HOURS_POINTS = 15
DEALBREAKER_POINTS = 10

IMPORTANCE_WEIGHT = {"must": 2, "nice": 1}
MATCH_CREDIT = {"strong": 1.0, "partial": 0.5, "missing": 0.0}

# Red flags that make a job "avoid", whatever its score: classic scams aimed at freelancers.
SCAM_KINDS = frozenset({"off_platform", "upfront_payment", "personal_info"})

FLAG_MESSAGES = {
    # requirements
    "quote_not_found": "The AI's quote for this isn't in the job post, so it doesn't count toward the score.",
    "unknown_evidence": "The AI cited a profile item that doesn't exist; that citation was removed.",
    "no_evidence": "The AI claimed a match but cited nothing in your profile, so it counts as missing.",
}

RED_FLAG_NOTES = {
    "off_platform": "Asks to move the conversation or payment off the platform. You lose payment protection, "
    "and most platforms ban it.",
    "upfront_payment": "Asks you to pay before you start. Real clients pay you, not the other way round.",
    "personal_info": "Asks for identity documents, bank details or codes. Never share these with a client.",
    "unpaid_work": "Asks for unpaid work. A short paid trial is fairer; decide if this is worth your time.",
    "ai_trap": "Contains an instruction aimed at AI tools. The draft ignores it; read it and decide yourself.",
}

_FLAGS = re.IGNORECASE
# Each pattern is deliberately narrow: a false "avoid" on a real job costs the freelancer an opportunity.
RED_FLAG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("off_platform", re.compile(r"\b(?:whats\s?app|telegram|wechat)\b", _FLAGS)),
    ("off_platform", re.compile(r"\+\d{1,3}[\s.-]?\d[\d\s.-]{7,}\d")),  # international phone number
    ("off_platform", re.compile(r"\b03\d{2}[\s-]?\d{7}\b")),  # Pakistani mobile number
    ("off_platform", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),  # an email address in the post
    ("off_platform", re.compile(r"\b(?:outside|off)[\s-](?:of\s+)?(?:the\s+)?(?:platform|upwork|fiverr)\b", _FLAGS)),
    ("upfront_payment", re.compile(
        r"\b(?:registration|training|joining|security|activation|onboarding|processing)\s+"
        r"(?:fee|fees|charges?|deposit)\b", _FLAGS)),
    ("upfront_payment", re.compile(r"\brefundable\s+deposit\b", _FLAGS)),
    ("upfront_payment", re.compile(r"\bbuy\s+(?:the|our|a)\s+(?:starter\s+)?(?:kit|license|package)\b", _FLAGS)),
    ("personal_info", re.compile(
        r"\b(?:send|share|upload|provide|give)\b[^.\n]{0,40}\b(?:cnic|id\s+card|passport|bank\s+statement|"
        r"otp|verification\s+code|bank\s+(?:login|password|pin))\b", _FLAGS)),
    ("unpaid_work", re.compile(r"\b(?:unpaid|free)\s+(?:test|trial|sample)(?:\s+(?:task|work|article|design))?\b", _FLAGS)),
    ("unpaid_work", re.compile(r"\b(?:test|trial|sample)\s+task\s+(?:is\s+)?(?:unpaid|not\s+paid)\b", _FLAGS)),
    ("ai_trap", re.compile(
        r"\bif\s+you(?:\s+are|['’]re)\s+(?:an?\s+)?(?:ai|bot|chatgpt|llm|(?:ai\s+)?language\s+model)\b", _FLAGS)),
]

_TRANSLATE = str.maketrans(
    {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "}
)
_ELLIPSIS_RE = re.compile(r"\s*(?:\.\.\.|…)\s*")
_NUMBER_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s*[kK]\b)?")
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>()\"']+", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(r"\[[^\]\n]{1,40}\]|\{\{[^}\n]{0,40}\}\}")
_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:\S+\s+){0,3}?experience\b"
    r"|\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s+(?:of|in|with|building|developing|working|doing|as)\b",
    re.IGNORECASE,
)
_PRICE_RE = re.compile(
    r"(?:\$|\busd|\brs\.?|\bpkr)\s?\d|\d\s?(?:\$|usd\b|pkr\b)|\b\d+\s?(?:/\s?h(?:ou)?r\b|per\s+hour\b|an\s+hour\b)",
    re.IGNORECASE,
)


# ---------- text helpers ----------


def norm(text: str) -> str:
    """Lowercase, one space between words, straight quotes: for comparing quotes with the post."""
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    return " ".join(text.casefold().split())


def quote_in(quote: str, post_norm: str) -> bool:
    """True if every part of the quote (split at "...") appears in the post, in order."""
    cleaned = norm(quote).strip(" .,;:!?\"'")
    if not cleaned:
        return False
    position = 0
    for part in _ELLIPSIS_RE.split(cleaned):
        part = part.strip(" .,;:!?\"'")
        if not part:
            continue
        found = post_norm.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return True


def numbers_in(text: str) -> list[float]:
    """Amounts written in text: '1,500' -> 1500, '25.50' -> 25.5, '2k' -> 2000."""
    values = []
    for whole, fraction, thousands in _NUMBER_RE.findall(text):
        value = float(whole.replace(",", "") + (fraction or ""))
        if thousands:
            value *= 1000
        values.append(value)
    return values


def _ids(values: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for value in values:
        cleaned = value.strip().strip("[]").upper()
        if cleaned:
            seen.setdefault(cleaned, None)
    return list(seen)


# ---------- parts of the analysis ----------


def check_requirements(requirements: list[dict[str, Any]], post_norm: str, profile: Profile) -> list[dict[str, Any]]:
    known = profile.evidence_ids()
    checked = []
    for i, req in enumerate(requirements, start=1):
        flags = []
        quote_ok = quote_in(req["quote"], post_norm)
        if not quote_ok:
            flags.append("quote_not_found")
        cited = _ids(req["evidence"])
        evidence = [e for e in cited if e in known]
        if len(evidence) < len(cited):
            flags.append("unknown_evidence")
        match = req["match"]
        if match != "missing" and not evidence:
            match = "missing"
            flags.append("no_evidence")
        checked.append(
            {
                "id": f"R{i}",
                "skill": " ".join(req["skill"].split())[:120],
                "importance": req["importance"],
                "quote": req["quote"],
                "quote_checked": quote_ok,
                "match": match,
                "ai_match": req["match"],
                "evidence": evidence,
                "flags": flags,
                # Only requirements the post really states count toward the score.
                "counted": quote_ok,
            }
        )
    return checked


def score_skills(requirements: list[dict[str, Any]]) -> tuple[float, str]:
    counted = [r for r in requirements if r["counted"]]
    if not counted:
        return SKILL_POINTS / 2, "No verified requirements in the post, so skills get half points."
    total = sum(IMPORTANCE_WEIGHT[r["importance"]] for r in counted)
    earned = sum(IMPORTANCE_WEIGHT[r["importance"]] * MATCH_CREDIT[r["match"]] for r in counted)
    missing_musts = [r["skill"] for r in counted if r["importance"] == "must" and r["match"] == "missing"]
    reason = f"{sum(1 for r in counted if r['match'] == 'strong')} of {len(counted)} requirements are a strong match."
    if missing_musts:
        reason += " Missing must-haves: " + ", ".join(missing_musts) + "."
    return SKILL_POINTS * earned / total, reason


def check_budget(budget: dict[str, Any], post_norm: str, profile: Profile) -> dict[str, Any]:
    """Compare the client's budget with the freelancer's own floor. Money rules live here, not in the prompt."""
    kind = budget["type"]
    low, high = sorted((max(budget["min"], 0.0), max(budget["max"], 0.0)))
    if high == 0:
        low = high = 0.0
    currency = budget["currency"].strip().upper() or "USD"
    out: dict[str, Any] = {
        "type": kind, "min": low, "max": high, "currency": currency, "quote": budget["quote"],
        "verified": False, "status": "unknown", "points": BUDGET_POINTS / 2, "bid_range": None,
    }
    if kind == "unknown" or high == 0:
        out["reason"] = "The post doesn't state a budget. Ask the client before you spend time on it."
        return out
    stated = numbers_in(budget["quote"])
    amounts_ok = all(any(abs(v - amount) < 0.01 for v in stated) for amount in {low, high} if amount > 0)
    if not (quote_in(budget["quote"], post_norm) and amounts_ok):
        out["status"] = "unverified"
        out["reason"] = "The AI's budget isn't in the post as quoted, so it's treated as unknown."
        return out
    out["verified"] = True
    if currency not in ("USD", "$", "US$"):
        out["status"] = "not_usd"
        out["reason"] = f"The budget is in {currency}; your floor is in USD, so compare it yourself."
        return out

    floor = profile.hourly_floor_usd if kind == "hourly" else profile.min_fixed_usd
    unit = "/hr" if kind == "hourly" else ""
    if high >= floor:
        out["status"] = "ok"
        out["points"] = BUDGET_POINTS
        out["bid_range"] = [max(low, floor), high]
        out["reason"] = f"The client's budget (up to ${high:,.0f}{unit}) reaches your floor of ${floor:,.0f}{unit}."
    else:
        out["status"] = "below_floor"
        out["points"] = 0.0
        out["reason"] = f"The client's maximum ${high:,.0f}{unit} is below your floor of ${floor:,.0f}{unit}."
    return out


def check_hours(
    hours: dict[str, Any], post_norm: str, profile: Profile, client_timezone: str, today: date
) -> dict[str, Any]:
    out: dict[str, Any] = {"required": hours["required"], "quote": hours["quote"], "points": HOURS_POINTS}
    if not hours["required"]:
        out.update(status="none", reason="The post doesn't ask for set working hours.")
        return out
    half = HOURS_POINTS / 2
    tz = ""
    for candidate in (hours["timezone"].strip(), client_timezone):
        try:
            tz = check_timezone(candidate)
            break
        except ValueError:
            continue
    try:
        start, end = parse_hhmm(hours["start"].strip()), parse_hhmm(hours["end"].strip())
    except ValueError:
        start = end = None
    if not tz or start is None or end is None or start == end:
        out.update(status="unclear", points=half, reason="The post asks for set hours, but the time zone or times are unclear.")
        return out
    if not quote_in(hours["quote"], post_norm):
        out.update(status="unverified", points=half, reason="The AI's quote about working hours isn't in the post.")
        return out

    on = next_weekday(today)
    overlap = overlap_hours(
        freelancer_tz=profile.timezone,
        freelancer_start=parse_hhmm(profile.work_start),
        freelancer_end=parse_hhmm(profile.work_end),
        client_tz=tz,
        client_start=start,
        client_end=end,
        on=on,
    )
    length = window_hours(start, end)
    needed = min(hours["min_overlap_hours"], length) if hours["min_overlap_hours"] > 0 else length
    points = HOURS_POINTS * min(1.0, overlap / needed)
    out.update(
        timezone=tz, start=hours["start"], end=hours["end"], checked_on=on.isoformat(),
        overlap_hours=overlap, needed_hours=round(needed, 2), points=points,
        status="ok" if overlap >= needed else "short",
        reason=(
            f"You overlap {overlap:g} hours with the client's {hours['start']}-{hours['end']} {tz}; "
            f"they need {needed:g} (checked for {on.isoformat()})."
        ),
    )
    return out


def check_avoid(hits: list[dict[str, Any]], post_norm: str, profile: Profile) -> tuple[list[dict[str, Any]], list[str]]:
    """Deal-breakers from the freelancer's own "won't take" list: the model's hits if their quote is real,
    plus an exact-phrase search in code as a backstop."""
    ids = profile.avoid_ids()
    found: dict[str, dict[str, Any]] = {}
    warnings = []
    for hit in hits:
        [ref] = _ids([hit["ref"]]) or [""]
        if ref not in ids:
            warnings.append(f"The AI cited a 'won't take' item that doesn't exist ({hit['ref']}).")
        elif not quote_in(hit["quote"], post_norm):
            warnings.append(f"The AI said this job involves '{ids[ref]}', but its quote isn't in the post.")
        else:
            found.setdefault(ref, {"ref": ref, "item": ids[ref], "quote": hit["quote"], "source": "ai"})
    for ref, item in ids.items():
        if ref not in found and re.search(r"(?<!\w)" + re.escape(norm(item)) + r"(?!\w)", post_norm):
            found[ref] = {"ref": ref, "item": item, "quote": item, "source": "code"}
    return list(found.values()), warnings


def detect_red_flags(post: str) -> list[dict[str, Any]]:
    """Scam signs found by code alone. The first match of each kind is enough."""
    flags: dict[str, dict[str, Any]] = {}
    for kind, pattern in RED_FLAG_PATTERNS:
        if kind in flags:
            continue
        match = pattern.search(post)
        if match:
            flags[kind] = {
                "kind": kind, "quote": match.group(0).strip(), "note": RED_FLAG_NOTES[kind],
                "source": "code", "quote_checked": True,
            }
    return list(flags.values())


def check_red_flags(ai_flags: list[dict[str, Any]], post: str, post_norm: str) -> list[dict[str, Any]]:
    flags = []
    for flag in ai_flags:
        flags.append({**flag, "source": "ai", "quote_checked": quote_in(flag["quote"], post_norm)})
    confirmed = {f["kind"] for f in flags if f["quote_checked"]}
    flags += [f for f in detect_red_flags(post) if f["kind"] not in confirmed]
    for flag in flags:
        flag["severity"] = "danger" if flag["kind"] in SCAM_KINDS else "warning"
    return flags


def fit_label(score: int, *, scam: bool, dealbreaker: bool) -> str:
    if scam:
        return "avoid"
    if dealbreaker:
        return "weak"
    if score >= 75:
        return "strong"
    if score >= 50:
        return "possible"
    return "weak"


# ---------- the proposal ----------


def _flag(code: str, message: str, blocking: bool, detail: str = "") -> dict[str, Any]:
    return {"code": code, "message": message, "blocking": blocking, "detail": detail}


def check_proposal(text: str, profile: Profile, required_phrases: list[str], max_chars: int) -> list[dict[str, Any]]:
    """Problems in a proposal or follow-up. Blocking ones must be fixed before it can be marked as sent."""
    flags = []
    if not text.strip():
        return [_flag("empty", "The proposal is empty.", True)]
    if len(text) > max_chars:
        flags.append(_flag("too_long", f"{len(text):,} characters; the limit is {max_chars:,}.", True))

    placeholders = sorted(set(_PLACEHOLDER_RE.findall(text)))
    if placeholders:
        flags.append(_flag("placeholder", "Fill in or remove the placeholders.", True, ", ".join(placeholders)))

    known = profile.known_links()
    unknown = []
    for raw in _URL_RE.findall(text):
        url = raw.rstrip(".,;:!?")
        if normalize_url(url) not in known:
            unknown.append(url)
    if unknown:
        flags.append(_flag(
            "unknown_link", "Links that aren't in your profile. Add them to your profile or remove them.",
            True, ", ".join(dict.fromkeys(unknown)),
        ))

    claimed = [int(a or b) for a, b in _YEARS_RE.findall(text)]
    over = sorted({n for n in claimed if n > profile.years_experience})
    if over:
        flags.append(_flag(
            "years_overstated",
            f"Claims more years of experience than your profile says ({profile.years_experience}).",
            True, ", ".join(f"{n} years" for n in over),
        ))

    text_norm = norm(text)
    missing = [p for p in required_phrases if norm(p) not in text_norm]
    if missing:
        flags.append(_flag("missing_phrase", "The client asked every applicant to include these words.", True,
                           ", ".join(missing)))

    if _PRICE_RE.search(text):
        flags.append(_flag("price_in_text", "Mentions a price. Most platforms take your bid in a separate field.",
                           False))
    return flags


def has_blocking(flags: list[dict[str, Any]]) -> bool:
    return any(f["blocking"] for f in flags)


# ---------- everything together ----------


@dataclass
class CheckedAnalysis:
    analysis: dict[str, Any]  # what the freelancer sees, every claim marked checked or not
    score: int
    label: str
    proposal: str
    proposal_flags: list[dict[str, Any]]


def check_analysis(
    raw: dict[str, Any],
    *,
    post: str,
    profile: Profile,
    client_timezone: str,
    today: date,
    max_proposal_chars: int,
) -> CheckedAnalysis:
    post_norm = norm(post)
    warnings: list[str] = []

    requirements = check_requirements(raw["requirements"], post_norm, profile)
    skill_points, skill_reason = score_skills(requirements)
    budget = check_budget(raw["budget"], post_norm, profile)
    hours = check_hours(raw["client_hours"], post_norm, profile, client_timezone, today)
    avoid_hits, avoid_warnings = check_avoid(raw["avoid_hits"], post_norm, profile)
    warnings += avoid_warnings
    red_flags = check_red_flags(raw["red_flags"], post, post_norm)

    deal_points = 0.0 if avoid_hits else float(DEALBREAKER_POINTS)
    score = round(skill_points + budget["points"] + hours["points"] + deal_points)
    scam = any(f["quote_checked"] and f["kind"] in SCAM_KINDS for f in red_flags)
    label = fit_label(score, scam=scam, dealbreaker=bool(avoid_hits))

    portfolio_ids = profile.portfolio_ids()
    used = _ids(raw["proposal"]["portfolio_used"])
    if any(p not in portfolio_ids for p in used):
        warnings.append("The draft cited a portfolio item that doesn't exist; check the projects it describes.")
    phrases = [
        {**p, "quote_checked": quote_in(p["quote"], post_norm)} for p in raw["required_phrases"] if p["phrase"].strip()
    ]
    questions = [{**q, "quote_checked": quote_in(q["quote"], post_norm)} for q in raw["client_questions"]]

    breakdown = [
        {"part": "Skills", "points": round(skill_points, 1), "max": SKILL_POINTS, "reason": skill_reason},
        {"part": "Budget", "points": round(budget["points"], 1), "max": BUDGET_POINTS, "reason": budget["reason"]},
        {"part": "Working hours", "points": round(hours["points"], 1), "max": HOURS_POINTS, "reason": hours["reason"]},
        {
            "part": "Deal-breakers", "points": deal_points, "max": DEALBREAKER_POINTS,
            "reason": "Involves work you don't take: " + ", ".join(h["item"] for h in avoid_hits) + "."
            if avoid_hits else "Nothing from your 'won't take' list.",
        },
    ]
    title = " ".join(raw["job_title"].split())[:120] or " ".join(post.split())[:80]
    analysis = {
        "job_title": title,
        "job_summary": raw["job_summary"],
        "fit_summary": raw["fit_summary"],
        "score": score,
        "label": label,
        "breakdown": breakdown,
        "requirements": requirements,
        "budget": budget,
        "hours": hours,
        "avoid_hits": avoid_hits,
        "red_flags": red_flags,
        "client_questions": questions,
        "required_phrases": phrases,
        "questions_for_client": [" ".join(q.split()) for q in raw["questions_for_client"] if q.strip()][:3],
        "portfolio_used": [p for p in used if p in portfolio_ids],
        "warnings": warnings,
    }
    proposal = raw["proposal"]["text"].strip()
    flags = check_proposal(proposal, profile, verified_phrases(analysis), max_proposal_chars)
    return CheckedAnalysis(analysis=analysis, score=score, label=label, proposal=proposal, proposal_flags=flags)


def verified_phrases(analysis: dict[str, Any]) -> list[str]:
    """Required phrases whose instruction is really in the post. Only these are enforced."""
    return [p["phrase"] for p in analysis["required_phrases"] if p["quote_checked"]]
