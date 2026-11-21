"""The business the receptionist answers for: services, prices, opening hours, bays.

Loaded from a JSON file (samples/raftaar-auto-care.json). Everything a caller can
book is calculated here in plain code: which slots exist, whether a bay is free,
whether a time is too soon or too far ahead. The model never decides availability;
it asks `find_slots` and reads back what the code returned.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

Interval = tuple[datetime, datetime]


class BusinessConfigError(ValueError):
    """The business file is missing something or has a value that can't work."""


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    minutes: int
    price: int  # in the business currency, whole units
    price_note: str  # said with the price, e.g. "oil and filter are extra"


@dataclass(frozen=True)
class Business:
    name: str
    city: str
    address: str
    timezone: str
    currency: str
    bays: int  # bookings that can run at the same time
    slot_step_minutes: int  # slots start on this grid: 09:00, 09:30, ...
    min_notice_minutes: int  # no bookings that start sooner than this from now
    booking_window_days: int  # how far ahead callers can book
    hours: dict[int, list[tuple[time, time]]]  # weekday (0 = Monday) -> open intervals
    closed_dates: frozenset[date]
    services: dict[str, Service]
    policies: list[str]  # short facts the receptionist may repeat, e.g. "pick-up and drop: no"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def local(self, moment: datetime) -> datetime:
        return moment.astimezone(self.tz)

    def at(self, day: date, clock: time) -> datetime:
        return datetime.combine(day, clock, tzinfo=self.tz)

    def prices(self) -> frozenset[int]:
        return frozenset(s.price for s in self.services.values())

    def open_intervals(self, day: date) -> list[Interval]:
        if day in self.closed_dates:
            return []
        return [(self.at(day, start), self.at(day, end)) for start, end in self.hours.get(day.weekday(), [])]

    def last_bookable_day(self, now: datetime) -> date:
        return self.local(now).date() + timedelta(days=self.booking_window_days)

    def check_slot(self, service: Service, start: datetime, busy: list[Interval], now: datetime) -> str | None:
        """None if `service` can start at `start`, otherwise a reason code the caller can be told about."""
        start = self.local(start)
        end = start + timedelta(minutes=service.minutes)
        day = start.date()
        if day < self.local(now).date() or day > self.last_bookable_day(now):
            return "outside_booking_window"
        intervals = self.open_intervals(day)
        if not intervals:
            return "closed"
        if not any(open_ <= start and end <= close for open_, close in intervals):
            return "outside_hours"
        if (start.hour * 60 + start.minute) % self.slot_step_minutes or start.second or start.microsecond:
            return "not_a_slot_start"
        if start < now + timedelta(minutes=self.min_notice_minutes):
            return "too_soon"
        if max_overlap(busy, start, end) >= self.bays:
            return "full"
        return None

    def free_slots(self, service: Service, day: date, busy: list[Interval], now: datetime) -> list[datetime]:
        """Every start time on `day` where `service` fits, in order."""
        step = timedelta(minutes=self.slot_step_minutes)
        slots = []
        for open_, close in self.open_intervals(day):
            # First grid point at or after opening time.
            minutes = open_.hour * 60 + open_.minute
            start = open_ + timedelta(minutes=(-minutes) % self.slot_step_minutes)
            while start + timedelta(minutes=service.minutes) <= close:
                if self.check_slot(service, start, busy, now) is None:
                    slots.append(start)
                start += step
        return slots

    def describe(self) -> str:
        """The business facts for the system prompt. Deterministic, so the prompt cache keeps working."""
        lines = [f"Business: {self.name}, {self.address}, {self.city}.", f"Prices are in {self.currency}."]
        lines.append("Services (id: name, duration, price):")
        for s in self.services.values():
            note = f" ({s.price_note})" if s.price_note else ""
            lines.append(f"- {s.id}: {s.name}, {s.minutes} minutes, {self.currency} {s.price:,}{note}")
        lines.append("Opening hours:")
        for weekday, name in enumerate(WEEKDAY_NAMES):
            spans = self.hours.get(weekday, [])
            text = ", ".join(f"{a:%H:%M}-{b:%H:%M}" for a, b in spans) if spans else "closed"
            lines.append(f"- {name}: {text}")
        if self.closed_dates:
            lines.append("Also closed on: " + ", ".join(d.isoformat() for d in sorted(self.closed_dates)) + ".")
        lines.append(
            f"Bookings: at least {self.min_notice_minutes} minutes ahead, at most {self.booking_window_days} days ahead."
        )
        if self.policies:
            lines.append("Policies:")
            lines.extend(f"- {p}" for p in self.policies)
        return "\n".join(lines)


def max_overlap(busy: list[Interval], start: datetime, end: datetime) -> int:
    """The largest number of busy intervals running at the same moment inside [start, end)."""
    events: list[tuple[datetime, int]] = []
    for b_start, b_end in busy:
        lo, hi = max(b_start, start), min(b_end, end)
        if lo < hi:
            events.append((lo, 1))
            events.append((hi, -1))
    # At the same instant, an ending interval frees its bay before a new one starts.
    events.sort(key=lambda e: (e[0], e[1]))
    running = peak = 0
    for _, change in events:
        running += change
        peak = max(peak, running)
    return peak


def _clock(value: Any, where: str) -> time:
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        raise BusinessConfigError(f"{where}: {value!r} is not a time like 09:30") from None


def _positive_int(data: dict[str, Any], key: str, default: int | None = None) -> int:
    value = data.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise BusinessConfigError(f"{key} must be a whole number of 1 or more")
    return value


def parse_business(data: dict[str, Any]) -> Business:
    for key in ("name", "city", "timezone", "currency", "hours", "services"):
        if not data.get(key):
            raise BusinessConfigError(f"The business file needs {key!r}")
    try:
        ZoneInfo(str(data["timezone"]))
    except (ZoneInfoNotFoundError, ValueError):
        raise BusinessConfigError(f"Unknown timezone {data['timezone']!r}; use a name like Asia/Karachi") from None

    step = _positive_int(data, "slot_step_minutes", 30)
    hours: dict[int, list[tuple[time, time]]] = {}
    for key, spans in dict(data["hours"]).items():
        if key not in WEEKDAYS:
            raise BusinessConfigError(f"hours: {key!r} is not one of {', '.join(WEEKDAYS)}")
        parsed = []
        for span in spans:
            if not isinstance(span, list) or len(span) != 2:
                raise BusinessConfigError(f"hours.{key}: each entry is [\"09:00\", \"13:00\"]")
            start, end = _clock(span[0], f"hours.{key}"), _clock(span[1], f"hours.{key}")
            if start >= end:
                raise BusinessConfigError(f"hours.{key}: {span[0]} is not before {span[1]}")
            parsed.append((start, end))
        parsed.sort()
        for (_, prev_end), (next_start, _) in zip(parsed, parsed[1:]):
            if next_start < prev_end:
                raise BusinessConfigError(f"hours.{key}: opening hours overlap")
        hours[WEEKDAYS.index(key)] = parsed

    services: dict[str, Service] = {}
    for raw in data["services"]:
        sid = str(raw.get("id", ""))
        if not sid.replace("_", "").isalnum() or not sid.islower():
            raise BusinessConfigError(f"Service id {sid!r} must be lower-case letters, digits and _")
        if sid in services:
            raise BusinessConfigError(f"Service id {sid!r} is used twice")
        minutes = _positive_int(raw, "minutes")
        if minutes % step:
            raise BusinessConfigError(f"Service {sid!r}: minutes must be a multiple of slot_step_minutes ({step})")
        price = raw.get("price")
        if not isinstance(price, int) or isinstance(price, bool) or price < 0:
            raise BusinessConfigError(f"Service {sid!r}: price must be a whole number")
        services[sid] = Service(sid, str(raw.get("name") or sid), minutes, price, str(raw.get("price_note", "")))

    try:
        closed = frozenset(date.fromisoformat(d) for d in data.get("closed_dates", []))
    except ValueError:
        raise BusinessConfigError("closed_dates must be dates like 2026-12-25") from None

    return Business(
        name=str(data["name"]),
        city=str(data["city"]),
        address=str(data.get("address", "")),
        timezone=str(data["timezone"]),
        currency=str(data["currency"]),
        bays=_positive_int(data, "bays", 1),
        slot_step_minutes=step,
        min_notice_minutes=_positive_int(data, "min_notice_minutes", 60),
        booking_window_days=_positive_int(data, "booking_window_days", 14),
        hours=hours,
        closed_dates=closed,
        services=services,
        policies=[str(p) for p in data.get("policies", [])],
    )


def load_business(path: Path) -> Business:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BusinessConfigError(f"Business file not found: {path} (RECEPTION_BUSINESS_FILE)") from None
    except json.JSONDecodeError as exc:
        raise BusinessConfigError(f"{path.name} is not valid JSON: {exc}") from None
    return parse_business(data)
