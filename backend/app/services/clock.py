"""Single source of 'now' so tests can freeze and move time."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

_fixed: datetime | None = None


def utcnow() -> datetime:
    return _fixed.astimezone(timezone.utc) if _fixed else datetime.now(timezone.utc)


def now_in(tz: str) -> datetime:
    return utcnow().astimezone(ZoneInfo(tz))


def freeze(at: datetime | None) -> None:
    global _fixed
    _fixed = at


def advance(**kw) -> None:
    global _fixed
    _fixed = (_fixed or datetime.now(timezone.utc)) + timedelta(**kw)
