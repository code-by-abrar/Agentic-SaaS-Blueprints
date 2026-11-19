"""The khata rules as pure functions: every rule has a test."""

from datetime import datetime, timedelta, timezone

import pytest

from app.db import iso
from app.ledger import (
    check_new_entry,
    check_reminder,
    check_reversal,
    match_customers,
    reminder_text,
    whatsapp_link,
)

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)


def decide(kind="credit", amount=500, balance=1000, recent=(), allow_duplicate=False):
    return check_new_entry(
        kind=kind,
        amount=amount,
        balance=balance,
        recent_entries=list(recent),
        now=NOW,
        confirm_above=10_000,
        max_entry=500_000,
        duplicate_window_minutes=10,
        allow_duplicate=allow_duplicate,
    )


def entry(kind="credit", amount=500, minutes_ago=2, status="confirmed", **extra):
    return {
        "id": "E-AAAAAA",
        "kind": kind,
        "amount": amount,
        "delta": amount if kind == "credit" else -amount,
        "status": status,
        "created_at": iso(NOW - timedelta(minutes=minutes_ago)),
        **extra,
    }


# ---------- new entries ----------


def test_small_credit_is_saved() -> None:
    assert decide().kind == "confirmed"


def test_payment_up_to_the_balance_is_saved() -> None:
    assert decide(kind="payment", amount=1000, balance=1000).kind == "confirmed"


@pytest.mark.parametrize("amount", [0, -50])
def test_zero_or_negative_amounts_are_rejected(amount) -> None:
    assert decide(amount=amount).kind == "rejected"


def test_amount_above_the_hard_limit_is_rejected_as_a_likely_typo() -> None:
    result = decide(amount=500_001)
    assert result.kind == "rejected"
    assert "typo" in result.message


def test_payment_larger_than_the_balance_is_rejected() -> None:
    result = decide(kind="payment", amount=1500, balance=1000)
    assert result.kind == "rejected"
    assert "Rs 1,000" in result.message


def test_unknown_kind_is_rejected() -> None:
    assert decide(kind="gift").kind == "rejected"


def test_large_entry_waits_for_the_shopkeeper() -> None:
    assert decide(amount=10_001).kind == "pending"
    assert decide(amount=10_000).kind == "confirmed"  # the limit itself is allowed


def test_same_entry_twice_within_the_window_asks_first() -> None:
    result = decide(recent=[entry(minutes_ago=3)])
    assert result.kind == "needs_confirmation"
    assert "allow_duplicate=true" in result.message


def test_duplicate_check_can_be_overridden_after_the_shopkeeper_confirms() -> None:
    assert decide(recent=[entry(minutes_ago=3)], allow_duplicate=True).kind == "confirmed"


@pytest.mark.parametrize(
    "recent",
    [
        entry(minutes_ago=11),  # outside the window
        entry(amount=501),  # different amount
        entry(kind="payment"),  # different kind
        entry(status="rejected"),  # rejected entries don't count
    ],
)
def test_not_a_duplicate(recent) -> None:
    assert decide(recent=[recent]).kind == "confirmed"


def test_hard_limits_win_over_the_duplicate_check() -> None:
    assert decide(amount=0, recent=[entry(amount=0)]).kind == "rejected"


# ---------- reversals ----------


def test_confirmed_entry_can_be_reversed() -> None:
    assert check_reversal(entry(), already_reversed=False, balance=1000).allowed


@pytest.mark.parametrize(
    ("the_entry", "already", "balance", "reason"),
    [
        (None, False, 0, "No entry"),
        (entry(kind="reversal"), False, 1000, "itself a correction"),
        (entry(status="pending"), False, 1000, "still pending"),
        (entry(status="rejected"), False, 1000, "never counted"),
        (entry(), True, 1000, "already been reversed"),
        (entry(amount=500), False, 300, "shop would owe"),
    ],
)
def test_reversal_rules(the_entry, already, balance, reason) -> None:
    result = check_reversal(the_entry, already_reversed=already, balance=balance)
    assert not result.allowed
    assert reason in result.message


def test_reversing_a_payment_is_always_safe() -> None:
    assert check_reversal(entry(kind="payment", amount=500), already_reversed=False, balance=0).allowed


# ---------- reminders ----------


def test_reminder_needs_a_balance() -> None:
    assert not check_reminder(balance=0, last_reminder=None, now=NOW, cooldown_days=3).allowed


def test_reminder_cooldown() -> None:
    recent = {"created_at": iso(NOW - timedelta(days=2))}
    old = {"created_at": iso(NOW - timedelta(days=3))}
    assert not check_reminder(balance=100, last_reminder=recent, now=NOW, cooldown_days=3).allowed
    assert check_reminder(balance=100, last_reminder=old, now=NOW, cooldown_days=3).allowed


def test_reminder_text_uses_the_exact_amount() -> None:
    text = reminder_text(shop_name="Bismillah General Store", customer_name="Bilal Khan", balance=5000)
    assert "Bilal Khan" in text and "Rs 5,000" in text and "Bismillah General Store" in text


def test_whatsapp_link_uses_international_format() -> None:
    link = whatsapp_link("0399-0000104", "Rs 5,000 baqi")
    assert link == "https://wa.me/923990000104?text=Rs%205%2C000%20baqi"
    assert whatsapp_link("", "x") is None


# ---------- finding customers ----------

CUSTOMERS = [
    {"id": "C-001", "name": "Ahmed Raza", "label": "gali 3"},
    {"id": "C-002", "name": "Ahmed", "label": "doodh wala"},
    {"id": "C-004", "name": "Bilal Khan", "label": ""},
]


def ids(query: str) -> list[str]:
    return [c["id"] for c in match_customers(query, CUSTOMERS)]


def test_same_first_name_returns_every_match() -> None:
    assert sorted(ids("Ahmed")) == ["C-001", "C-002"]


@pytest.mark.parametrize("query", ["Ahmad", "ahmed", "AHMED"])
def test_spelling_variants_match(query) -> None:
    assert "C-002" in ids(query)


def test_label_narrows_the_match() -> None:
    assert ids("Ahmed doodh wala") == ["C-002"]
    assert ids("Billal") == ["C-004"]


def test_no_match() -> None:
    assert ids("Zainab") == []
    assert ids("   ") == []
