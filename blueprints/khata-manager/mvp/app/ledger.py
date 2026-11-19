"""The khata rules, as pure functions: easy to read, test and change.

Design rule: money rules live in code, not in the prompt. The model turns
"Ahmed ko 500 ka saman diya" into a tool call; these functions decide whether
that entry is allowed, needs the shopkeeper's confirmation, or is refused.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any, Literal
from urllib.parse import quote

from .db import parse_iso


def rupees(amount: int) -> str:
    return f"Rs {amount:,}"


# ---------- new entries ----------


@dataclass(frozen=True)
class EntryDecision:
    kind: Literal["confirmed", "pending", "needs_confirmation", "rejected"]
    message: str


def check_new_entry(
    *,
    kind: str,
    amount: int,
    balance: int,
    recent_entries: list[dict[str, Any]],
    now: datetime,
    confirm_above: int,
    max_entry: int,
    duplicate_window_minutes: int,
    allow_duplicate: bool,
) -> EntryDecision:
    """Decide what happens to a new credit (udhaar) or payment (wapsi) entry.

    Order matters: hard limits first, then the duplicate check (ask the
    shopkeeper), then the confirmation threshold.
    """
    if kind not in ("credit", "payment"):
        return EntryDecision("rejected", "kind must be 'credit' or 'payment'.")
    if amount <= 0:
        return EntryDecision("rejected", "The amount must be more than zero.")
    if amount > max_entry:
        return EntryDecision(
            "rejected",
            f"{rupees(amount)} is above the {rupees(max_entry)} limit for one entry. "
            "This is usually a typo; ask the shopkeeper for the correct amount.",
        )
    if kind == "payment" and amount > balance:
        return EntryDecision(
            "rejected",
            f"Payment of {rupees(amount)} is more than the balance of {rupees(balance)}. "
            "Advance payments are not supported; ask the shopkeeper to check the amount.",
        )
    if not allow_duplicate:
        window = timedelta(minutes=duplicate_window_minutes)
        for entry in recent_entries:
            if (
                entry["kind"] == kind
                and entry["amount"] == amount
                and entry["status"] != "rejected"
                and now - parse_iso(entry["created_at"]) <= window
            ):
                return EntryDecision(
                    "needs_confirmation",
                    f"The same {kind} of {rupees(amount)} was recorded {_ago(now, entry['created_at'])} "
                    f"(entry {entry['id']}). Nothing was saved. Ask the shopkeeper whether this is a second, "
                    "separate entry; only if they say yes, call record_entry again with allow_duplicate=true.",
                )
    if amount > confirm_above:
        return EntryDecision(
            "pending",
            f"Saved as PENDING because it is above {rupees(confirm_above)}. It does not count in the balance "
            "until the shopkeeper taps Confirm in the Pending list.",
        )
    return EntryDecision("confirmed", "Saved.")


def _ago(now: datetime, created_at: str) -> str:
    minutes = int((now - parse_iso(created_at)).total_seconds() // 60)
    return "just now" if minutes < 1 else f"{minutes} min ago"


# ---------- corrections ----------


@dataclass(frozen=True)
class ReversalDecision:
    allowed: bool
    message: str


def check_reversal(entry: dict[str, Any] | None, *, already_reversed: bool, balance: int) -> ReversalDecision:
    """Mistakes are corrected with a reversal entry, never by editing or deleting."""
    if entry is None:
        return ReversalDecision(False, "No entry with that ID.")
    if entry["kind"] == "reversal":
        return ReversalDecision(False, "This entry is itself a correction and cannot be reversed.")
    if entry["status"] == "pending":
        return ReversalDecision(False, "This entry is still pending. The shopkeeper can Reject it in the Pending list.")
    if entry["status"] == "rejected":
        return ReversalDecision(False, "This entry was rejected and never counted, so there is nothing to undo.")
    if already_reversed:
        return ReversalDecision(False, "This entry has already been reversed.")
    if balance - entry["delta"] < 0:
        return ReversalDecision(
            False,
            f"Reversing it would make the balance {rupees(balance - entry['delta'])} (the shop would owe the "
            "customer). Reverse the later payment first, or check with the shopkeeper.",
        )
    return ReversalDecision(True, "Reversed.")


# ---------- reminders ----------


@dataclass(frozen=True)
class ReminderDecision:
    allowed: bool
    message: str


def check_reminder(
    *, balance: int, last_reminder: dict[str, Any] | None, now: datetime, cooldown_days: int
) -> ReminderDecision:
    if balance <= 0:
        return ReminderDecision(False, "This customer owes nothing, so no reminder is needed.")
    if last_reminder is not None:
        sent = parse_iso(last_reminder["created_at"])
        if now - sent < timedelta(days=cooldown_days):
            return ReminderDecision(
                False,
                f"A reminder was already prepared on {sent.date().isoformat()}. "
                f"At most one reminder every {cooldown_days} days, so customers are not pestered.",
            )
    return ReminderDecision(True, "ok")


def reminder_text(*, shop_name: str, customer_name: str, balance: int) -> str:
    """Fixed, polite Roman Urdu template. The amount comes from the database, never from the model."""
    return (
        f"Assalam o Alaikum {customer_name}, {shop_name} ki taraf se yaad-dehani: "
        f"aap ke khate mein {rupees(balance)} baqi hain. Jab mumkin ho ada kar dein. Shukriya!"
    )


def whatsapp_link(phone: str, text: str) -> str | None:
    """A wa.me link that opens WhatsApp with the message typed in. The shopkeeper presses send."""
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return None
    if digits.startswith("0"):
        digits = "92" + digits[1:]  # Pakistani local format 03xx... -> 923xx...
    return f"https://wa.me/{digits}?text={quote(text)}"


# ---------- finding customers by name ----------


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", "", value.lower()).strip()


def _token_score(query: str, candidate: str) -> float:
    q_tokens, c_tokens = query.split(), candidate.split()
    if not q_tokens or not c_tokens:
        return 0.0
    # Every query word must match some word of the name (Ahmad ~ Ahmed, Billal ~ Bilal).
    scores = [max(SequenceMatcher(None, q, c).ratio() for c in c_tokens) for q in q_tokens]
    return min(scores)


def match_customers(query: str, customers: list[dict[str, Any]], threshold: float = 0.8) -> list[dict[str, Any]]:
    """Customers whose name or label matches the query, best match first.

    Roman Urdu has no fixed spelling, so we compare word by word with a fuzzy
    ratio instead of requiring an exact match.
    """
    q = normalize_name(query)
    if not q:
        return []
    scored = []
    for customer in customers:
        haystack = normalize_name(f"{customer['name']} {customer.get('label', '')}")
        score = 1.0 if q in haystack else _token_score(q, haystack)
        if score >= threshold:
            scored.append((score, customer))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    return [customer for _score, customer in scored]
