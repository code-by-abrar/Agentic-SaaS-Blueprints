"""Small rules that code enforces, not the model: phone numbers, prices in replies, booking codes.

Each function here is plain, deterministic and unit-tested (tests/test_rules.py).
"""

from __future__ import annotations

import re
import secrets

# Urdu (Extended Arabic-Indic) and Arabic-Indic digits, which speech-to-text and
# Claude sometimes write in Urdu replies.
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# Booking codes are read out over the phone, so leave out characters that sound or
# look alike: 0/O, 1/I/L, 2/Z, 5/S, 8/B, G/J, Q.
CODE_ALPHABET = "ACDEFHKMNPRTUVWXY34679"
CODE_LENGTH = 4

_CURRENCY = r"(?<!\w)(?:rs\.?|pkr|rupees?|rupay|rupaye|rupe|روپے|روپیہ|روپیے)"
_AMOUNT = r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MONEY_RE = re.compile(
    rf"{_CURRENCY}\s*{_AMOUNT}|{_AMOUNT}\s*(?:/-)?\s*{_CURRENCY}", re.IGNORECASE
)
_ARABIC_SCRIPT = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


def to_ascii_digits(text: str) -> str:
    return text.translate(_DIGITS)


def normalize_phone(raw: str, country_code: str = "92") -> str | None:
    """A phone number in E.164 form (+923001234567), or None if it can't be a phone number.

    Accepts what callers say and what speech-to-text writes: "0300-1234567",
    "0300 123 4567", "+92 300 1234567", "923001234567", "00923001234567".
    """
    text = to_ascii_digits(raw).strip()
    plus = text.startswith("+")
    digits = re.sub(r"\D", "", text)
    if not digits:
        return None
    if plus:
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = country_code + digits[1:]
    elif digits.startswith(country_code) and len(digits) >= len(country_code) + 9:
        pass
    elif country_code == "92" and len(digits) == 10 and digits.startswith("3"):
        digits = country_code + digits  # a mobile number said without the leading 0
    else:
        return None
    if not 9 <= len(digits) <= 15:
        return None
    if digits.startswith("92") and digits[2:3] == "3" and len(digits) != 12:
        return None  # Pakistani mobile numbers are 03xx + 7 digits
    return "+" + digits


def local_phone(e164: str, country_code: str = "92") -> str:
    """The way a local caller writes and says their number: +923001234567 -> 0300-1234567."""
    prefix = "+" + country_code
    if not e164.startswith(prefix):
        return e164
    rest = "0" + e164[len(prefix):]
    if country_code == "92" and rest.startswith("03") and len(rest) == 11:
        return f"{rest[:4]}-{rest[4:]}"
    return rest


def new_code(prefix: str = "") -> str:
    return prefix + "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def spell_code(code: str) -> str:
    """K7MP -> "K, 7, M, P", so text-to-speech reads it one character at a time."""
    return ", ".join(code)


def amounts_in(text: str) -> list[int]:
    """Money amounts written with a currency word: "Rs 6,500", "1000 rupees", "۳۵۰۰ روپے"."""
    found = []
    for match in MONEY_RE.finditer(to_ascii_digits(text)):
        number = match.group(1) or match.group(2)
        found.append(int(number.replace(",", "")))
    return found


def unknown_amounts(text: str, allowed: frozenset[int]) -> list[int]:
    """Amounts in a reply that aren't on the price list. The reply must not be spoken.

    Only list prices pass, not totals of several services: with six prices, the totals
    of any two or three cover so many round numbers (1,500 + 3,500 = a made-up
    "Rs 5,000 discount price") that the check would let invented prices through.
    The prompt asks for each price separately instead.
    """
    return [a for a in amounts_in(text) if a not in allowed]


def reply_language(text: str) -> str:
    """'ur' if the reply is in Urdu script, else 'en'. The browser picks a voice from it.

    Roman Urdu is written in Latin letters, so it gets 'en' and an English voice.
    """
    return "ur" if _ARABIC_SCRIPT.search(text) else "en"


def clean_spoken(text: str) -> str:
    """Strip markdown that a text-to-speech voice would read aloud ("asterisk asterisk")."""
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.MULTILINE)
    return " ".join(text.split())
