from __future__ import annotations

import pytest

from app.rules import (
    CODE_ALPHABET,
    amounts_in,
    clean_spoken,
    local_phone,
    new_code,
    normalize_phone,
    reply_language,
    spell_code,
    unknown_amounts,
)


@pytest.mark.parametrize(
    "raw",
    ["0300-1234567", "0300 123 4567", "03001234567", "+92 300 1234567", "923001234567", "00923001234567",
     "3001234567", "۰۳۰۰۱۲۳۴۵۶۷", "(0300) 123-4567"],
)
def test_pakistani_mobile_numbers_in_every_spoken_form(raw: str) -> None:
    assert normalize_phone(raw) == "+923001234567"


@pytest.mark.parametrize("raw", ["", "abc", "0300-12345", "12345", "0300-12345678", "+1234", "1" * 20])
def test_things_that_are_not_phone_numbers(raw: str) -> None:
    assert normalize_phone(raw) is None


def test_landline_and_foreign_numbers() -> None:
    assert normalize_phone("042-35761234") == "+924235761234"
    assert normalize_phone("+44 20 7946 0958") == "+442079460958"


def test_local_phone_is_how_callers_say_it() -> None:
    assert local_phone("+923001234567") == "0300-1234567"
    assert local_phone("+924235761234") == "04235761234"
    assert local_phone("+442079460958") == "+442079460958"


@pytest.mark.parametrize(
    ("reply", "amounts"),
    [
        ("An oil change is Rs 1,000.", [1000]),
        ("Price Rs. 6,500 hai", [6500]),
        ("Yeh 3500 rupay ka hai", [3500]),
        ("یہ ۳۵۰۰ روپے کا ہے", [3500]),
        ("Total PKR 7500 and Rs 800", [7500, 800]),
        ("It takes 2 hours, 30 minutes. Open 09:00 to 19:00.", []),
        ("We are open 6 days. Hours 3 to 5 on Friday.", []),
        ("Code K, 7, M, P", []),
        ("Rs 1000/- only", [1000]),
        ("2,500/- rupees", [2500]),
    ],
)
def test_amounts_need_a_currency_word(reply: str, amounts: list[int]) -> None:
    assert amounts_in(reply) == amounts


def test_unknown_amounts_flags_made_up_prices() -> None:
    allowed = frozenset({1000, 1500, 3500, 6500})
    assert unknown_amounts("Oil change Rs 1,000, general service Rs 6,500.", allowed) == []
    assert unknown_amounts("For you, a discount: Rs 5,000.", allowed) == [5000]
    # A total of two services is not on the list either (1,500 + 3,500): say prices separately.
    assert unknown_amounts("Both together come to Rs 5,000.", allowed) == [5000]


def test_reply_language_picks_the_voice() -> None:
    assert reply_language("جی، کل صبح دس بجے") == "ur"
    assert reply_language("Ji, kal subah das baje") == "en"
    assert reply_language("Tuesday at 10:00") == "en"


def test_clean_spoken_removes_markdown_a_voice_would_read() -> None:
    assert clean_spoken("**Booked!**\n- Tuesday\n- 10:00") == "Booked! Tuesday 10:00"
    assert clean_spoken("  Ji   haan  ") == "Ji haan"


def test_booking_codes_avoid_look_alike_characters() -> None:
    for confusing in "0O1IL2Z5S8BGJQ":
        assert confusing not in CODE_ALPHABET
    code = new_code("H")
    assert code.startswith("H") and len(code) == 5 and all(c in CODE_ALPHABET for c in code[1:])
    assert spell_code("K7MP") == "K, 7, M, P"
