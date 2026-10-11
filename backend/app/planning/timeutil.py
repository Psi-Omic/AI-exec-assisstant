"""Time helpers. All user-facing times use the user's timezone."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def parse_hhmm(value: str) -> time:
    h, m = str(value).strip().split(":")
    return time(int(h), int(m))


def at(day: date, hhmm: str | time, tz: ZoneInfo) -> datetime:
    t = parse_hhmm(hhmm) if isinstance(hhmm, str) else hhmm
    return datetime.combine(day, t, tzinfo=tz)


def in_quiet_hours(now: datetime, quiet_start: str, quiet_end: str) -> bool:
    start, end, t = parse_hhmm(quiet_start), parse_hhmm(quiet_end), now.timetz().replace(tzinfo=None)
    if start == end:
        return False
    if start < end:
        return start <= t < end
    return t >= start or t < end


def quiet_hours_end(now: datetime, quiet_start: str, quiet_end: str) -> datetime:
    if not in_quiet_hours(now, quiet_start, quiet_end):
        return now
    candidate = datetime.combine(now.date(), parse_hhmm(quiet_end), tzinfo=now.tzinfo)
    return candidate if candidate > now else candidate + timedelta(days=1)


def to_aware(value: datetime | str, tz: ZoneInfo) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)


def fmt_date(d: date | None) -> str:
    return d.strftime("%a %d %b") if d else "no date"
