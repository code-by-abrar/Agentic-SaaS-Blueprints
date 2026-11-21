"""The receptionist's tools: what Claude can ask for, and the rules the code enforces.

Claude decides what to say and which tool to call. The code decides what is true:
which slots exist, whether a bay is free, whether a booking may be confirmed or
cancelled. Every tool returns JSON; a refused action comes back as
{"ok": false, "error": <code>, "message": <what to do instead>} so the model can
recover in its next sentence.

The two rules that matter most:
- Read back before any change. A held slot can be confirmed only in a LATER caller
  turn than the one it was held in, so the caller has heard the details and
  answered. Cancelling works the same way after find_booking.
- Bookings and cancellations need the caller's phone number, and a cancellation
  only works if the number matches the booking.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from .business import WEEKDAY_NAMES, Business, Service
from .config import Settings
from .db import Database, from_iso, utc_iso
from .rules import local_phone, new_code, normalize_phone, spell_code

logger = logging.getLogger("reception")

MAX_SLOTS_LISTED = 6  # a caller can't remember more than a few times read aloud
MAX_NAME_CHARS = 80
MAX_REASON_CHARS = 300
MAX_CALLBACKS_PER_CALL = 3
CODE_RE = re.compile(r"[^A-Z0-9]")


@dataclass(frozen=True)
class TurnContext:
    call_id: str
    turn_no: int  # the caller turn being answered (1 = first thing the caller said)
    now: datetime


@dataclass
class ToolOutcome:
    name: str
    ok: bool
    code: str  # "ok" or the error code
    content: dict[str, Any]
    ends_call: bool = False
    changed: list[str] = field(default_factory=list)  # booking codes or hold ids this call touched

    def as_result(self) -> str:
        return json.dumps(self.content, ensure_ascii=False)


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def tool_definitions(business: Business) -> list[dict[str, Any]]:
    """Tool definitions for the Messages API. Built only from the business file, so they stay
    byte-identical from call to call and the prompt cache keeps working."""
    service_ids = list(business.services)
    service = {"type": "string", "enum": service_ids, "description": "The service id from the price list."}
    day = {"type": "string", "description": "Date as YYYY-MM-DD in the business's time zone."}
    phone = {"type": "string", "description": "The caller's phone number as they said it, digits only is fine."}
    tools = [
        {
            "name": "find_slots",
            "description": "List free start times for one service on one date. Always call this before offering "
                           "a time; never guess availability. If the day has nothing, the result suggests the "
                           "next day that does.",
            "input_schema": _schema({
                "service_id": service,
                "date": day,
                "earliest_time": {"type": "string",
                                  "description": "HH:MM if the caller wants a time at or after this, else empty."},
            }),
        },
        {
            "name": "hold_slot",
            "description": "Reserve a slot for a few minutes once the caller has chosen it and given name, phone "
                           "and car. Then read the returned read_back to the caller and ask them to confirm. "
                           "A successful hold replaces this call's earlier hold; a failed one keeps it.",
            "input_schema": _schema({
                "service_id": service,
                "date": day,
                "start_time": {"type": "string", "description": "HH:MM, one of the times find_slots returned."},
                "customer_name": {"type": "string"},
                "phone": phone,
                "car": {"type": "string", "description": "Make and model, e.g. Honda City 2019."},
            }),
        },
        {
            "name": "confirm_booking",
            "description": "Turn a held slot into a booking. Only after the caller heard the read_back and said "
                           "yes in a later turn. Read the booking code back, one character at a time.",
            "input_schema": _schema({"hold_id": {"type": "string"}}),
        },
        {
            "name": "find_booking",
            "description": "Look up an existing booking by its code and the phone number it was made with, "
                           "to tell the caller its details or before cancelling it.",
            "input_schema": _schema({
                "booking_code": {"type": "string", "description": "The 4-character code, e.g. K7MP."},
                "phone": phone,
            }),
        },
        {
            "name": "cancel_booking",
            "description": "Cancel a booking. Only after find_booking returned it, you read it back, and the "
                           "caller confirmed in a later turn that they want it cancelled. To move a booking, "
                           "cancel it and book the new time.",
            "input_schema": _schema({"booking_code": {"type": "string"}, "phone": phone}),
        },
        {
            "name": "request_callback",
            "description": "Ask a person from the workshop to call the caller back. Use it for anything you "
                           "can't do: complaints, price questions not on the list, parts, a car already in the "
                           "workshop, or whenever the caller asks for a human.",
            "input_schema": _schema({
                "name": {"type": "string", "description": "The caller's name, or empty if they didn't say."},
                "phone": phone,
                "reason": {"type": "string", "description": "One sentence for the staff member."},
            }),
        },
        {
            "name": "end_call",
            "description": "End the call when the caller has nothing else. Call it first, then say goodbye in "
                           "your reply: words written before a tool call are not spoken.",
            "input_schema": _schema({}),
        },
    ]
    for tool in tools:
        tool["strict"] = True
    return tools


def day_label(day: date) -> str:
    """2026-11-24 -> "Tuesday 24 November". Weekdays come from code: models get them wrong."""
    return f"{WEEKDAY_NAMES[day.weekday()]} {day.day} {day:%B}"


class ToolBox:
    def __init__(self, db: Database, business: Business, settings: Settings):
        self.db = db
        self.business = business
        self.settings = settings

    # ---- helpers -------------------------------------------------------------

    @staticmethod
    def _fail(name: str, code: str, message: str) -> ToolOutcome:
        return ToolOutcome(name, False, code, {"ok": False, "error": code, "message": message})

    def _service(self, service_id: str) -> Service | None:
        return self.business.services.get(service_id)

    def _date(self, raw: str) -> date | None:
        try:
            return date.fromisoformat(raw.strip())
        except ValueError:
            return None

    @staticmethod
    def _clock(raw: str) -> time | None:
        try:
            parsed = time.fromisoformat(raw.strip())
        except ValueError:
            return None
        return parsed.replace(second=0, microsecond=0)

    def _phone(self, raw: str) -> str | None:
        return normalize_phone(raw)

    def _price_text(self, service: Service) -> str:
        note = f" ({service.price_note})" if service.price_note else ""
        return f"{self.business.currency} {service.price:,}{note}"

    def _describe(self, row: dict[str, Any]) -> dict[str, Any]:
        service = self._service(row["service_id"])
        start = self.business.local(from_iso(row["start_at"]))
        return {
            "service": service.name if service else row["service_id"],
            "date": start.date().isoformat(),
            "day": day_label(start.date()),
            "time": f"{start:%H:%M}",
            "customer_name": row["customer_name"],
            "car": row["car"],
            "phone": local_phone(row["phone"]),
        }

    def _window_problem(self, day: date, now: datetime) -> str | None:
        today = self.business.local(now).date()
        if day < today:
            return f"That date has passed. Today is {day_label(today)} ({today.isoformat()})."
        last = self.business.last_bookable_day(now)
        if day > last:
            return f"Bookings open only up to {day_label(last)} ({last.isoformat()})."
        return None

    # ---- dispatch --------------------------------------------------------------

    def execute(self, name: str, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return self._fail(name, "unknown_tool", f"There is no tool called {name}.")
        try:
            return handler(args, ctx)
        except (KeyError, TypeError, AttributeError):
            # strict tool use should make this impossible; never crash the call over it.
            logger.exception("Bad arguments for %s", name)
            return self._fail(name, "bad_arguments", "The tool arguments were incomplete. Try again.")
        except sqlite3.OperationalError:
            logger.exception("Database busy in %s", name)
            return self._fail(name, "busy", "The booking system is busy. Try once more.")

    # ---- tools -----------------------------------------------------------------

    def _tool_find_slots(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        name = "find_slots"
        service = self._service(args["service_id"])
        if service is None:
            return self._fail(name, "unknown_service", "Use a service id from the price list.")
        day = self._date(args["date"])
        if day is None:
            return self._fail(name, "invalid_date", "Give the date as YYYY-MM-DD.")
        problem = self._window_problem(day, ctx.now)
        if problem:
            return self._fail(name, "outside_booking_window", problem)
        earliest = None
        if args.get("earliest_time", "").strip():
            earliest = self._clock(args["earliest_time"])
            if earliest is None:
                return self._fail(name, "invalid_time", "Give earliest_time as HH:MM, or leave it empty.")

        slots = self._slots(service, day, ctx.now, earliest)
        content: dict[str, Any] = {
            "ok": True,
            "service": service.name,
            "minutes": service.minutes,
            "price": self._price_text(service),
            "date": day.isoformat(),
            "day": day_label(day),
            "slots": [f"{s:%H:%M}" for s in slots[:MAX_SLOTS_LISTED]],
            "more_slots_later_that_day": max(0, len(slots) - MAX_SLOTS_LISTED),
        }
        if not slots:
            content["why_none"] = "closed" if not self.business.open_intervals(day) else "fully booked or too soon"
            nearest = self._next_day_with_slots(service, day, ctx.now)
            if nearest:
                next_day, next_slots = nearest
                content["next_available"] = {"date": next_day.isoformat(), "day": day_label(next_day),
                                             "slots": [f"{s:%H:%M}" for s in next_slots[:3]]}
        return ToolOutcome(name, True, "ok", content)

    def _slots(self, service: Service, day: date, now: datetime, earliest: time | None) -> list[datetime]:
        start = self.business.at(day, time(0, 0))
        busy = self.db.busy_between(start, start + timedelta(days=1), now)
        slots = self.business.free_slots(service, day, busy, now)
        if earliest:
            slots = [s for s in slots if s.time() >= earliest]
        return slots

    def _next_day_with_slots(self, service: Service, day: date, now: datetime) -> tuple[date, list[datetime]] | None:
        last = self.business.last_bookable_day(now)
        candidate = day + timedelta(days=1)
        while candidate <= last:
            slots = self._slots(service, candidate, now, None)
            if slots:
                return candidate, slots
            candidate += timedelta(days=1)
        return None

    def _tool_hold_slot(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        name = "hold_slot"
        service = self._service(args["service_id"])
        if service is None:
            return self._fail(name, "unknown_service", "Use a service id from the price list.")
        day, clock = self._date(args["date"]), self._clock(args["start_time"])
        if day is None or clock is None:
            return self._fail(name, "invalid_time", "Give date as YYYY-MM-DD and start_time as HH:MM.")
        customer = " ".join(str(args["customer_name"]).split())[:MAX_NAME_CHARS]
        car = " ".join(str(args["car"]).split())[:MAX_NAME_CHARS]
        if not customer:
            return self._fail(name, "missing_name", "Ask for the caller's name first.")
        if not car:
            return self._fail(name, "missing_car", "Ask which car it is (make and model) first.")
        phone = self._phone(str(args["phone"]))
        if phone is None:
            return self._fail(name, "invalid_phone",
                              "That is not a full phone number. Ask the caller to say it again, digit by digit.")

        start = self.business.at(day, clock)
        end = start + timedelta(minutes=service.minutes)
        hold_id = new_code("H")
        with self.db.transaction() as con:
            # This call's own hold doesn't count against capacity: holding again replaces it. It is
            # released only once the new slot is reserved, so a caller who asks for a time that turns
            # out to be full keeps the slot they already had.
            busy = self.db.busy_intervals(con, start, end, ctx.now, exclude_call=ctx.call_id)
            reason = self.business.check_slot(service, start, busy, ctx.now)
            if reason is None:
                con.execute("UPDATE holds SET status = 'released' WHERE call_id = ? AND status = 'active'",
                            (ctx.call_id,))
                con.execute(
                    """INSERT INTO holds (id, call_id, service_id, start_at, end_at, customer_name, phone, car,
                                          turn_no, expires_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')""",
                    (hold_id, ctx.call_id, service.id, utc_iso(start), utc_iso(end), customer, phone, car,
                     ctx.turn_no, utc_iso(ctx.now + timedelta(minutes=self.settings.hold_minutes))),
                )
        if reason is not None:
            messages = {
                "full": "That time was just taken. Call find_slots again and offer another time.",
                "too_soon": f"Bookings need at least {self.business.min_notice_minutes} minutes' notice.",
                "closed": "The workshop is closed that day.",
                "outside_hours": "The service doesn't fit inside opening hours at that time.",
                "not_a_slot_start": "Use one of the start times find_slots returned.",
                "outside_booking_window": self._window_problem(day, ctx.now) or "That date can't be booked.",
            }
            return self._fail(name, reason, messages.get(reason, "That slot can't be held."))

        local = self.business.local(start)
        read_back = (
            f"{service.name} on {day_label(local.date())} at {local:%H:%M}, for {customer}, {car}, "
            f"phone {local_phone(phone)}. Price {self._price_text(service)}."
        )
        content = {
            "ok": True,
            "hold_id": hold_id,
            "read_back": read_back,
            "expires_in_minutes": self.settings.hold_minutes,
            "next_step": "Read this back and ask the caller to confirm. Call confirm_booking only after they "
                         "say yes in their next turn.",
        }
        return ToolOutcome(name, True, "ok", content, changed=[hold_id])

    def _tool_confirm_booking(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        name = "confirm_booking"
        hold_id = str(args["hold_id"]).strip().upper()
        with self.db.transaction() as con:
            row = con.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
            hold = dict(row) if row else None
            if hold is None or hold["call_id"] != ctx.call_id:
                return self._fail(name, "unknown_hold", "No such hold in this call. Hold the slot first.")
            if hold["status"] == "confirmed":
                code = con.execute("SELECT code FROM bookings WHERE call_id = ? AND start_at = ? AND phone = ?",
                                   (ctx.call_id, hold["start_at"], hold["phone"])).fetchone()
                return self._fail(name, "already_confirmed",
                                  f"This hold is already booked as {code['code'] if code else 'a booking'}.")
            if hold["status"] != "active" or hold["expires_at"] <= utc_iso(ctx.now):
                return self._fail(name, "hold_expired",
                                  "The hold has expired or was replaced. Check the time is still free and hold again.")
            if hold["turn_no"] >= ctx.turn_no:
                # The rule that stops a booking nobody agreed to: the details must be read
                # back first, and the caller's answer comes in their NEXT turn.
                return self._fail(name, "not_read_back_yet",
                                  "The caller hasn't heard the details yet. Read back the hold and wait for "
                                  "their answer before confirming.")
            service = self._service(hold["service_id"])
            if service is None:
                return self._fail(name, "unknown_service", "This service is no longer offered. Request a callback.")
            code = self._insert_booking(con, hold, service, ctx)
            con.execute("UPDATE holds SET status = 'confirmed' WHERE id = ?", (hold_id,))
        content = {
            "ok": True,
            "booking_code": code,
            "spoken_code": spell_code(code),
            "booking": self._describe(hold),
            "next_step": "Tell the caller the booking is confirmed and read the code one character at a time.",
        }
        return ToolOutcome(name, True, "ok", content, changed=[code])

    def _insert_booking(self, con: sqlite3.Connection, hold: dict[str, Any], service: Service,
                        ctx: TurnContext) -> str:
        for _ in range(20):
            code = new_code()
            try:
                con.execute(
                    """INSERT INTO bookings (code, call_id, service_id, start_at, end_at, customer_name, phone, car,
                                             price, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'booked', ?)""",
                    (code, ctx.call_id, service.id, hold["start_at"], hold["end_at"], hold["customer_name"],
                     hold["phone"], hold["car"], service.price, utc_iso(ctx.now)),
                )
                return code
            except sqlite3.IntegrityError:
                continue  # the code is taken; draw another
        raise sqlite3.OperationalError("could not draw a free booking code")

    def _booking_for(self, raw_code: str, raw_phone: str) -> tuple[str, dict[str, Any] | None]:
        code = CODE_RE.sub("", str(raw_code).upper())
        phone = self._phone(str(raw_phone))
        booking = self.db.get_booking(code) if code else None
        # A wrong phone number looks exactly like a wrong code, so a caller can't
        # find out whether a code exists without knowing the number it was made with.
        if booking is None or phone is None or booking["phone"] != phone:
            return code, None
        return code, booking

    def _tool_find_booking(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        name = "find_booking"
        code, booking = self._booking_for(args["booking_code"], args["phone"])
        if booking is None:
            return self._fail(name, "not_found",
                              "No booking matches that code and phone number. Ask the caller to repeat both.")
        self.db.record_lookup(ctx.call_id, code, ctx.turn_no)
        start = from_iso(booking["start_at"])
        content = {"ok": True, "booking_code": code, "status": booking["status"], "booking": self._describe(booking),
                   "can_cancel": booking["status"] == "booked" and start > ctx.now}
        return ToolOutcome(name, True, "ok", content)

    def _tool_cancel_booking(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        name = "cancel_booking"
        code, booking = self._booking_for(args["booking_code"], args["phone"])
        if booking is None:
            return self._fail(name, "not_found", "No booking matches that code and phone number.")
        looked_up = self.db.lookup_turn(ctx.call_id, code)
        if looked_up is None or looked_up >= ctx.turn_no:
            return self._fail(name, "not_read_back_yet",
                              "Call find_booking, read the booking back, and cancel only after the caller "
                              "confirms in their next turn.")
        if booking["status"] != "booked":
            return self._fail(name, "already_cancelled", "This booking is already cancelled.")
        if from_iso(booking["start_at"]) <= ctx.now:
            return self._fail(name, "already_started", "This booking's time has passed. Request a callback instead.")
        with self.db.transaction() as con:
            con.execute(
                """UPDATE bookings SET status = 'cancelled', cancelled_at = ?, cancel_call_id = ?
                   WHERE code = ? AND status = 'booked'""",
                (utc_iso(ctx.now), ctx.call_id, code),
            )
        return ToolOutcome(name, True, "ok", {"ok": True, "cancelled": code, "booking": self._describe(booking)},
                           changed=[code])

    def _tool_request_callback(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        name = "request_callback"
        phone = self._phone(str(args["phone"]))
        if phone is None:
            return self._fail(name, "invalid_phone", "Ask for a phone number the staff can call back on.")
        reason = " ".join(str(args["reason"]).split())[:MAX_REASON_CHARS]
        if not reason:
            return self._fail(name, "missing_reason", "Say in one sentence what the caller needs.")
        if len(self.db.call_callbacks(ctx.call_id)) >= MAX_CALLBACKS_PER_CALL:
            return self._fail(name, "too_many_callbacks", "A callback is already requested for this call.")
        customer = " ".join(str(args["name"]).split())[:MAX_NAME_CHARS]
        callback_id = self.db.add_callback(ctx.call_id, customer, phone, reason, ctx.now)
        return ToolOutcome(name, True, "ok", {"ok": True, "callback_id": callback_id,
                                              "next_step": "Tell the caller someone from the workshop will call "
                                                           f"them back on {local_phone(phone)}."})

    def _tool_end_call(self, args: dict[str, Any], ctx: TurnContext) -> ToolOutcome:
        return ToolOutcome("end_call", True, "ok", {"ok": True}, ends_call=True)
