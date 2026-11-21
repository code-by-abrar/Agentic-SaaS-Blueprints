from __future__ import annotations

import copy
import json
from datetime import date, datetime, time, timedelta

import pytest

from app.business import BusinessConfigError, load_business, max_overlap, parse_business
from tests.conftest import SAMPLE
from tests.fakes import NOW

RAW = json.loads(SAMPLE.read_text(encoding="utf-8"))
TUESDAY = date(2026, 11, 24)
FRIDAY = date(2026, 11, 27)
SUNDAY = date(2026, 11, 29)
CHRISTMAS_FRIDAY = date(2026, 12, 25)


def raw(**changes):
    data = copy.deepcopy(RAW)
    data.update(changes)
    return data


def test_sample_loads(business) -> None:
    assert business.name == "Raftaar Auto Care"
    assert business.bays == 3
    assert list(business.services) == ["oil_change", "general_service", "ac_service", "brake_service",
                                       "computer_scan", "wash"]
    assert business.prices() == frozenset({1000, 6500, 3500, 2000, 1500, 800})


def test_opening_hours_with_friday_prayer_break_and_closed_days(business) -> None:
    assert [(a.time(), b.time()) for a, b in business.open_intervals(FRIDAY)] == [
        (time(9, 0), time(12, 30)), (time(14, 30), time(19, 0))]
    assert business.open_intervals(SUNDAY) == []
    assert business.open_intervals(CHRISTMAS_FRIDAY) == []  # closed_dates beats the weekday


def test_free_slots_follow_the_grid_and_fit_the_service(business) -> None:
    oil, general = business.services["oil_change"], business.services["general_service"]
    oil_slots = business.free_slots(oil, TUESDAY, [], NOW)
    assert f"{oil_slots[0]:%H:%M}" == "09:00" and f"{oil_slots[-1]:%H:%M}" == "18:30"
    assert len(oil_slots) == 20
    # A two-hour service can't start after 17:00, and on Friday not across the prayer break.
    assert f"{business.free_slots(general, TUESDAY, [], NOW)[-1]:%H:%M}" == "17:00"
    friday = [f"{s:%H:%M}" for s in business.free_slots(general, FRIDAY, [], NOW)]
    assert "10:30" in friday and "11:00" not in friday and "14:30" in friday


def test_today_needs_an_hour_of_notice(business) -> None:
    # NOW is 10:00 Monday; the first slot today is 11:00.
    slots = business.free_slots(business.services["wash"], date(2026, 11, 23), [], NOW)
    assert f"{slots[0]:%H:%M}" == "11:00"


def test_check_slot_reasons(business) -> None:
    oil = business.services["oil_change"]
    at = lambda d, hm: business.at(d, time.fromisoformat(hm))  # noqa: E731
    assert business.check_slot(oil, at(TUESDAY, "10:00"), [], NOW) is None
    assert business.check_slot(oil, at(SUNDAY, "10:00"), [], NOW) == "closed"
    assert business.check_slot(oil, at(TUESDAY, "08:30"), [], NOW) == "outside_hours"
    assert business.check_slot(oil, at(FRIDAY, "12:30"), [], NOW) == "outside_hours"
    assert business.check_slot(oil, at(TUESDAY, "10:15"), [], NOW) == "not_a_slot_start"
    assert business.check_slot(oil, at(date(2026, 11, 23), "10:30"), [], NOW) == "too_soon"
    assert business.check_slot(oil, at(date(2026, 12, 8), "10:00"), [], NOW) == "outside_booking_window"
    assert business.check_slot(oil, at(date(2026, 11, 20), "10:00"), [], NOW) == "outside_booking_window"


def test_bays_fill_up(business) -> None:
    ac = business.services["ac_service"]
    start = business.at(TUESDAY, time(10, 0))
    one = (start, start + timedelta(hours=1))
    assert business.check_slot(ac, start, [one, one], NOW) is None
    assert business.check_slot(ac, start, [one, one, one], NOW) == "full"
    # A booking that ends at 10:00 frees its bay for a 10:00 start.
    earlier = (start - timedelta(hours=1), start)
    assert business.check_slot(ac, start, [one, one, earlier], NOW) is None


def test_max_overlap_counts_the_busiest_moment() -> None:
    t = lambda h, m=0: datetime(2026, 11, 24, h, m)  # noqa: E731
    busy = [(t(9), t(11)), (t(10), t(10, 30)), (t(10, 15), t(12)), (t(13), t(14))]
    assert max_overlap(busy, t(9), t(12)) == 3
    assert max_overlap(busy, t(11), t(12)) == 1
    assert max_overlap(busy, t(12), t(13)) == 0


def test_describe_is_deterministic_and_lists_prices(business) -> None:
    text = business.describe()
    assert text == load_business(SAMPLE).describe()
    assert "- oil_change: Engine oil change, 30 minutes, Rs 1,000 (labour only" in text
    assert "- Friday: 09:00-12:30, 14:30-19:00" in text
    assert "- Sunday: closed" in text


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": ""}, "needs 'name'"),
        ({"timezone": "Mars/Base"}, "Unknown timezone"),
        ({"hours": {"monday": [["09:00", "17:00"]]}}, "is not one of"),
        ({"hours": {"mon": [["17:00", "09:00"]]}}, "is not before"),
        ({"hours": {"mon": [["09:00", "13:00"], ["12:00", "17:00"]]}}, "overlap"),
        ({"hours": {"mon": [["9am", "17:00"]]}}, "not a time"),
        ({"bays": 0}, "bays must be"),
        ({"services": [{"id": "Oil Change", "minutes": 30, "price": 1}]}, "lower-case"),
        ({"services": [{"id": "a", "minutes": 45, "price": 1}]}, "multiple of slot_step_minutes"),
        ({"services": [{"id": "a", "minutes": 30, "price": "1000"}]}, "price must be"),
        ({"services": [{"id": "a", "minutes": 30, "price": 1}, {"id": "a", "minutes": 30, "price": 1}]}, "twice"),
        ({"closed_dates": ["25-12-2026"]}, "closed_dates"),
    ],
)
def test_bad_business_files_fail_with_a_clear_message(changes, message) -> None:
    with pytest.raises(BusinessConfigError, match=message):
        parse_business(raw(**changes))


def test_missing_file(tmp_path) -> None:
    with pytest.raises(BusinessConfigError, match="not found"):
        load_business(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(BusinessConfigError, match="not valid JSON"):
        load_business(bad)
