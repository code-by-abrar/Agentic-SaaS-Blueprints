"""Working-hours overlap between the freelancer and the client, across time zones.

Done in code, not by the model: time zone math with daylight saving time is
exactly the kind of arithmetic a language model gets wrong. Many freelancers in
Pakistan work evening or night shifts for clients in the US, UK or Australia, so
windows that cross midnight (18:00 to 02:00) are normal and must work.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def next_weekday(day: date) -> date:
    """The same day if it is Monday to Friday, else the following Monday."""
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def window(day: date, start: time, end: time, tz: str) -> tuple[datetime, datetime]:
    """A working window starting on `day` in time zone `tz`, as UTC times.

    An end at or before the start means the next day. Converting to UTC makes
    every comparison and subtraction use real elapsed time, even on the day the
    clocks change.
    """
    zone = ZoneInfo(tz)
    end_day = day if end > start else day + timedelta(days=1)
    begin = datetime.combine(day, start, tzinfo=zone)
    finish = datetime.combine(end_day, end, tzinfo=zone)
    return begin.astimezone(timezone.utc), finish.astimezone(timezone.utc)


def window_hours(start: time, end: time) -> float:
    """Length of a window in hours on an ordinary day (no daylight-saving change)."""
    minutes = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
    if minutes <= 0:
        minutes += 24 * 60
    return minutes / 60


def overlap_hours(
    *,
    freelancer_tz: str,
    freelancer_start: time,
    freelancer_end: time,
    client_tz: str,
    client_start: time,
    client_end: time,
    on: date,
) -> float:
    """Hours of the client's window on `on` (their date) that the freelancer is working.

    The freelancer's windows on the day before, the same day and the day after
    are all checked, because a 10-hour time difference moves the overlap onto
    another calendar day.
    """
    client_begin, client_finish = window(on, client_start, client_end, client_tz)
    total = timedelta()
    for shift in (-1, 0, 1):
        begin, finish = window(on + timedelta(days=shift), freelancer_start, freelancer_end, freelancer_tz)
        latest_start = max(begin, client_begin)
        earliest_end = min(finish, client_finish)
        if earliest_end > latest_start:
            total += earliest_end - latest_start
    return round(total.total_seconds() / 3600, 2)
