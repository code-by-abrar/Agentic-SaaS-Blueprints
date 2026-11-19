"""Working-hours overlap across time zones, including night shifts and daylight saving time."""

from __future__ import annotations

from datetime import date

import pytest

from app.hours import next_weekday, overlap_hours, window, window_hours
from app.profile import parse_hhmm


def overlap(freelancer: tuple[str, str, str], client: tuple[str, str, str], on: date) -> float:
    return overlap_hours(
        freelancer_tz=freelancer[0], freelancer_start=parse_hhmm(freelancer[1]), freelancer_end=parse_hhmm(freelancer[2]),
        client_tz=client[0], client_start=parse_hhmm(client[1]), client_end=parse_hhmm(client[2]), on=on,
    )


KARACHI_AFTERNOON = ("Asia/Karachi", "14:00", "23:00")  # the sample profile: 09:00-18:00 UTC
NEW_YORK_DAY = ("America/New_York", "09:00", "17:00")


def test_sample_profile_overlaps_four_hours_with_new_york_in_winter() -> None:
    # Thursday 19 Nov 2026: New York is on EST (UTC-5), so 9-5 is 14:00-22:00 UTC.
    assert overlap(KARACHI_AFTERNOON, NEW_YORK_DAY, date(2026, 11, 19)) == 4.0


def test_daylight_saving_time_moves_the_overlap() -> None:
    # Wednesday 15 Jul 2026: EDT (UTC-4), so 9-5 is 13:00-21:00 UTC; Pakistan has no DST.
    assert overlap(KARACHI_AFTERNOON, NEW_YORK_DAY, date(2026, 7, 15)) == 5.0


def test_night_shift_that_crosses_midnight() -> None:
    # 18:00-02:00 in Karachi is 13:00-21:00 UTC; New York 9-5 EST is 14:00-22:00 UTC.
    assert overlap(("Asia/Karachi", "18:00", "02:00"), NEW_YORK_DAY, date(2026, 11, 19)) == 7.0


def test_client_ahead_of_the_freelancer_overlaps_on_the_previous_utc_day() -> None:
    # Sydney 9-5 on 19 Nov (AEDT, UTC+11) is 18 Nov 22:00 to 19 Nov 06:00 UTC.
    # Karachi 10-19 on 19 Nov is 05:00-14:00 UTC: one hour in common.
    assert overlap(("Asia/Karachi", "10:00", "19:00"), ("Australia/Sydney", "09:00", "17:00"), date(2026, 11, 19)) == 1.0


def test_no_overlap() -> None:
    assert overlap(("Asia/Karachi", "10:00", "19:00"), NEW_YORK_DAY, date(2026, 11, 19)) == 0.0


def test_window_uses_real_elapsed_time_on_the_day_the_clocks_change() -> None:
    # US clocks go back at 02:00 on Sunday 1 Nov 2026, so 00:00-04:00 is five real hours.
    begin, finish = window(date(2026, 11, 1), parse_hhmm("00:00"), parse_hhmm("04:00"), "America/New_York")
    assert (finish - begin).total_seconds() == 5 * 3600


@pytest.mark.parametrize(("start", "end", "hours"), [("09:00", "17:00", 8), ("18:00", "02:00", 8), ("22:30", "23:00", 0.5)])
def test_window_hours(start: str, end: str, hours: float) -> None:
    assert window_hours(parse_hhmm(start), parse_hhmm(end)) == hours


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 11, 19), date(2026, 11, 19)),  # Thursday stays
        (date(2026, 11, 21), date(2026, 11, 23)),  # Saturday -> Monday
        (date(2026, 11, 22), date(2026, 11, 23)),  # Sunday -> Monday
    ],
)
def test_next_weekday(day: date, expected: date) -> None:
    assert next_weekday(day) == expected
