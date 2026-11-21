"""The rules the code enforces, whatever the model asks for."""

from __future__ import annotations

from app.tools import MAX_SLOTS_LISTED, day_label, tool_definitions
from tests.fakes import PHONE, PHONE_E164, TODAY, TOMORROW, hold_args


def hold(toolbox, ctx, call_id, turn_no=1, **kwargs):
    return toolbox.execute("hold_slot", hold_args(**kwargs), ctx(call_id, turn_no))


def book(toolbox, ctx, call_id, start_time="11:00", **kwargs):
    """Hold in turn 1, confirm in turn 2. Returns the booking code."""
    held = hold(toolbox, ctx, call_id, 1, start_time=start_time, **kwargs)
    assert held.ok, held.content
    done = toolbox.execute("confirm_booking", {"hold_id": held.content["hold_id"]}, ctx(call_id, 2))
    assert done.ok, done.content
    return done.content["booking_code"]


# ---- definitions ---------------------------------------------------------------


def test_tool_definitions_are_strict_and_stable(business) -> None:
    tools = tool_definitions(business)
    assert [t["name"] for t in tools] == ["find_slots", "hold_slot", "confirm_booking", "find_booking",
                                          "cancel_booking", "request_callback", "end_call"]
    for tool in tools:
        schema = tool["input_schema"]
        assert tool["strict"] is True
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(schema["properties"])
    assert tools[0]["input_schema"]["properties"]["service_id"]["enum"] == list(business.services)
    assert tool_definitions(business) == tools  # same bytes every call: the prompt cache keeps working


def test_day_label_comes_from_the_calendar() -> None:
    from datetime import date

    assert day_label(date(2026, 11, 24)) == "Tuesday 24 November"
    assert day_label(date(2026, 12, 25)) == "Friday 25 December"


# ---- find_slots ------------------------------------------------------------------


def test_find_slots_lists_a_few_times_with_day_and_price(toolbox, new_call, ctx) -> None:
    out = toolbox.execute("find_slots", {"service_id": "ac_service", "date": TOMORROW, "earliest_time": ""},
                          ctx(new_call()))
    assert out.ok
    c = out.content
    assert c["day"] == "Tuesday 24 November"
    assert c["slots"] == ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30"]
    assert len(c["slots"]) == MAX_SLOTS_LISTED and c["more_slots_later_that_day"] == 13
    assert c["price"] == "Rs 3,500"


def test_find_slots_from_an_earliest_time(toolbox, new_call, ctx) -> None:
    out = toolbox.execute("find_slots", {"service_id": "oil_change", "date": TOMORROW, "earliest_time": "16:00"},
                          ctx(new_call()))
    assert out.content["slots"][:2] == ["16:00", "16:30"]


def test_closed_day_suggests_the_next_open_day(toolbox, new_call, ctx) -> None:
    out = toolbox.execute("find_slots", {"service_id": "wash", "date": "2026-11-29", "earliest_time": ""},
                          ctx(new_call()))
    assert out.ok and out.content["slots"] == []
    assert out.content["why_none"] == "closed"
    assert out.content["next_available"] == {"date": "2026-11-30", "day": "Monday 30 November",
                                             "slots": ["09:00", "09:30", "10:00"]}


def test_find_slots_refuses_bad_input(toolbox, new_call, ctx) -> None:
    call = new_call()
    cases = [
        ({"service_id": "oil_change", "date": "tomorrow", "earliest_time": ""}, "invalid_date"),
        ({"service_id": "oil_change", "date": "2026-11-20", "earliest_time": ""}, "outside_booking_window"),
        ({"service_id": "oil_change", "date": "2026-12-08", "earliest_time": ""}, "outside_booking_window"),
        ({"service_id": "oil_change", "date": TOMORROW, "earliest_time": "morning"}, "invalid_time"),
        ({"service_id": "teleport", "date": TOMORROW, "earliest_time": ""}, "unknown_service"),
    ]
    for args, code in cases:
        out = toolbox.execute("find_slots", args, ctx(call))
        assert (out.ok, out.code) == (False, code), args
        assert out.content["ok"] is False and out.content["message"]


def test_past_date_message_names_today(toolbox, new_call, ctx) -> None:
    out = toolbox.execute("find_slots", {"service_id": "wash", "date": "2026-11-01", "earliest_time": ""},
                          ctx(new_call()))
    assert "Today is Monday 23 November (2026-11-23)" in out.content["message"]


# ---- hold and confirm --------------------------------------------------------------


def test_hold_returns_a_read_back_with_local_phone_and_price(toolbox, new_call, ctx, db) -> None:
    call = new_call()
    out = hold(toolbox, ctx, call, phone="+92 300 1234567")
    assert out.ok
    assert out.content["read_back"] == (
        "Engine oil change on Tuesday 24 November at 11:00, for Ali Raza, Honda City 2019, phone 0300-1234567. "
        "Price Rs 1,000 (labour only; oil and filter are extra and depend on the car)."
    )
    row = db.get_hold(out.content["hold_id"])
    assert row["phone"] == PHONE_E164 and row["turn_no"] == 1 and row["status"] == "active"
    assert row["start_at"] == "2026-11-24T06:00:00+00:00"  # 11:00 in Lahore


def test_hold_needs_name_car_and_a_real_phone_number(toolbox, new_call, ctx) -> None:
    call = new_call()
    assert hold(toolbox, ctx, call, name="  ").code == "missing_name"
    assert hold(toolbox, ctx, call, car="").code == "missing_car"
    assert hold(toolbox, ctx, call, phone="0300 12345").code == "invalid_phone"
    assert hold(toolbox, ctx, call, start_time="10:15").code == "not_a_slot_start"
    assert hold(toolbox, ctx, call, day="2026-11-29").code == "closed"
    assert hold(toolbox, ctx, call, day=TODAY, start_time="10:30").code == "too_soon"


def test_holding_again_replaces_the_earlier_hold(toolbox, new_call, ctx, db) -> None:
    call = new_call()
    first = hold(toolbox, ctx, call, start_time="11:00")
    second = hold(toolbox, ctx, call, start_time="12:00")
    assert db.get_hold(first.content["hold_id"])["status"] == "released"
    assert db.get_hold(second.content["hold_id"])["status"] == "active"


def test_a_failed_hold_keeps_the_earlier_hold(toolbox, new_call, ctx, db) -> None:
    call = new_call()
    mine = hold(toolbox, ctx, call, start_time="10:00")
    for _ in range(3):
        book(toolbox, ctx, new_call(), start_time="12:00")
    # The caller asks for 12:00 instead, but it is full: they keep 10:00.
    assert hold(toolbox, ctx, call, start_time="12:00").code == "full"
    assert db.get_hold(mine.content["hold_id"])["status"] == "active"


def test_holding_the_last_bay_again_with_corrected_details(toolbox, new_call, ctx, db) -> None:
    for _ in range(2):
        book(toolbox, ctx, new_call(), start_time="11:00")
    call = new_call()
    first = hold(toolbox, ctx, call, start_time="11:00", phone="0300 7654321")
    # The caller corrects their number: their own hold doesn't count against the last bay.
    second = hold(toolbox, ctx, call, start_time="11:00")
    assert second.ok and db.get_hold(first.content["hold_id"])["status"] == "released"


def test_confirm_in_the_same_turn_is_refused(toolbox, new_call, ctx, db) -> None:
    call = new_call()
    held = hold(toolbox, ctx, call, turn_no=3)
    out = toolbox.execute("confirm_booking", {"hold_id": held.content["hold_id"]}, ctx(call, 3))
    assert (out.ok, out.code) == (False, "not_read_back_yet")
    assert db.call_bookings(call) == []


def test_confirm_in_a_later_turn_books_and_spells_the_code(toolbox, new_call, ctx, db) -> None:
    call = new_call()
    held = hold(toolbox, ctx, call, turn_no=1)
    out = toolbox.execute("confirm_booking", {"hold_id": held.content["hold_id"].lower()}, ctx(call, 2))
    assert out.ok
    code = out.content["booking_code"]
    assert out.content["spoken_code"] == ", ".join(code)
    assert out.content["booking"]["time"] == "11:00"
    booking = db.get_booking(code)
    assert (booking["status"], booking["price"], booking["call_id"]) == ("booked", 1000, call)
    assert db.get_hold(held.content["hold_id"])["status"] == "confirmed"
    again = toolbox.execute("confirm_booking", {"hold_id": held.content["hold_id"]}, ctx(call, 3))
    assert again.code == "already_confirmed" and code in again.content["message"]


def test_confirm_refuses_another_calls_hold_and_expired_holds(toolbox, new_call, ctx, clock) -> None:
    mine, theirs = new_call(), new_call()
    held = hold(toolbox, ctx, theirs)
    assert toolbox.execute("confirm_booking", {"hold_id": held.content["hold_id"]}, ctx(mine, 2)).code == "unknown_hold"
    assert toolbox.execute("confirm_booking", {"hold_id": "HXXXX"}, ctx(mine, 2)).code == "unknown_hold"
    clock.advance(minutes=11)
    out = toolbox.execute("confirm_booking", {"hold_id": held.content["hold_id"]}, ctx(theirs, 2))
    assert out.code == "hold_expired"


def test_holds_and_bookings_share_three_bays(toolbox, new_call, ctx) -> None:
    for _ in range(2):
        book(toolbox, ctx, new_call(), start_time="11:00")
    third = hold(toolbox, ctx, new_call(), start_time="11:00")  # held, not yet confirmed
    assert third.ok
    fourth = hold(toolbox, ctx, new_call(), start_time="11:00")
    assert (fourth.ok, fourth.code) == (False, "full")
    out = toolbox.execute("find_slots", {"service_id": "oil_change", "date": TOMORROW, "earliest_time": "10:30"},
                          ctx(new_call()))
    assert "11:00" not in out.content["slots"] and "10:30" in out.content["slots"]


def test_an_expired_hold_frees_its_bay(toolbox, new_call, ctx, clock) -> None:
    for _ in range(3):
        assert hold(toolbox, ctx, new_call(), start_time="11:00").ok
    assert hold(toolbox, ctx, new_call(), start_time="11:00").code == "full"
    clock.advance(minutes=10, seconds=1)
    assert hold(toolbox, ctx, new_call(), start_time="11:00").ok


# ---- find and cancel ------------------------------------------------------------------


def test_find_booking_needs_the_matching_phone(toolbox, new_call, ctx) -> None:
    code = book(toolbox, ctx, new_call())
    other = new_call()
    wrong = toolbox.execute("find_booking", {"booking_code": code, "phone": "0333-7654321"}, ctx(other))
    unknown = toolbox.execute("find_booking", {"booking_code": "AAAA", "phone": PHONE}, ctx(other))
    # Same answer for a wrong phone and an unknown code: no guessing which codes exist.
    assert wrong.content == unknown.content
    assert wrong.code == "not_found"
    found = toolbox.execute("find_booking", {"booking_code": f" {code[:2].lower()}-{code[2:]} ", "phone": PHONE},
                            ctx(other))
    assert found.ok and found.content["booking"]["customer_name"] == "Ali Raza" and found.content["can_cancel"]


def test_cancel_needs_a_read_back_in_an_earlier_turn(toolbox, new_call, ctx, db) -> None:
    code = book(toolbox, ctx, new_call())
    caller = new_call()
    args = {"booking_code": code, "phone": PHONE}
    assert toolbox.execute("cancel_booking", args, ctx(caller, 1)).code == "not_read_back_yet"
    toolbox.execute("find_booking", args, ctx(caller, 1))
    assert toolbox.execute("cancel_booking", args, ctx(caller, 1)).code == "not_read_back_yet"
    out = toolbox.execute("cancel_booking", args, ctx(caller, 2))
    assert out.ok and out.content["cancelled"] == code
    row = db.get_booking(code)
    assert (row["status"], row["cancel_call_id"]) == ("cancelled", caller)
    assert toolbox.execute("cancel_booking", args, ctx(caller, 3)).code == "already_cancelled"
    # The bay is free again.
    assert hold(toolbox, ctx, new_call(), start_time="11:00").ok


def test_cancel_with_a_wrong_phone_or_after_the_time_has_passed(toolbox, new_call, ctx, clock) -> None:
    code = book(toolbox, ctx, new_call(), day=TODAY, start_time="11:30")
    caller = new_call()
    assert toolbox.execute("cancel_booking", {"booking_code": code, "phone": "0333-7654321"},
                           ctx(caller, 2)).code == "not_found"
    toolbox.execute("find_booking", {"booking_code": code, "phone": PHONE}, ctx(caller, 1))
    clock.advance(hours=2)
    out = toolbox.execute("cancel_booking", {"booking_code": code, "phone": PHONE}, ctx(caller, 2))
    assert out.code == "already_started"


# ---- callback, end, errors ----------------------------------------------------------------


def test_request_callback(toolbox, new_call, ctx, db) -> None:
    call = new_call()
    bad = toolbox.execute("request_callback", {"name": "", "phone": "none", "reason": "x"}, ctx(call))
    assert bad.code == "invalid_phone"
    assert toolbox.execute("request_callback", {"name": "", "phone": PHONE, "reason": "  "},
                           ctx(call)).code == "missing_reason"
    for _ in range(3):
        out = toolbox.execute("request_callback", {"name": "Sana", "phone": PHONE,
                                                   "reason": "Complaint about last week's brake job."}, ctx(call))
        assert out.ok and "0300-1234567" in out.content["next_step"]
    assert toolbox.execute("request_callback", {"name": "Sana", "phone": PHONE, "reason": "Again"},
                           ctx(call)).code == "too_many_callbacks"
    [first, *_] = db.call_callbacks(call)
    assert (first["phone"], first["status"]) == (PHONE_E164, "open")


def test_end_call_and_unknown_tools(toolbox, new_call, ctx) -> None:
    call = new_call()
    assert toolbox.execute("end_call", {}, ctx(call)).ends_call is True
    assert toolbox.execute("transfer_money", {}, ctx(call)).code == "unknown_tool"
    assert toolbox.execute("hold_slot", {"service_id": "wash"}, ctx(call)).code == "bad_arguments"

