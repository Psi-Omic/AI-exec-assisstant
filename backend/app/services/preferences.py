"""User preferences: defaults, validation and conversational updates."""
from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

from ..models import User
from ..planning.timeutil import parse_hhmm
from .audit import audit

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

PLANNING_DEFAULTS = {
    "work_start": "09:00", "work_end": "18:00", "lunch_start": "13:00", "lunch_end": "13:45",
    "workdays": "Mon,Tue,Wed,Thu,Fri", "meeting_buffer_minutes": "10", "break_minutes": "10",
    "min_block_minutes": "30", "planning_buffer_ratio": "0.2",
}
NOTIFICATION_DEFAULTS = {
    "quiet_start": "22:00", "quiet_end": "07:00", "morning_enabled": "true", "evening_enabled": "true",
    "meeting_reminder_minutes": "20", "deadline_reminders": "true", "overdue_reminders": "false",
    # morning/evening check-ins on every day, not only work days (it's a personal assistant too)
    "checkins_every_day": "true",
}
TYPES = {
    "timezone": "tz", "morning_time": "hhmm", "evening_time": "hhmm",
    "work_start": "hhmm", "work_end": "hhmm", "lunch_start": "hhmm", "lunch_end": "hhmm", "workdays": "weekdays",
    "meeting_buffer_minutes": "int:0:60", "break_minutes": "int:0:60", "min_block_minutes": "int:5:240",
    "planning_buffer_ratio": "float:0:0.8",
    "quiet_start": "hhmm", "quiet_end": "hhmm", "morning_enabled": "bool", "evening_enabled": "bool",
    "checkins_every_day": "bool",
    "meeting_reminder_minutes": "int:0:240", "deadline_reminders": "bool", "overdue_reminders": "bool",
}
USER_COLUMNS = {"timezone", "morning_time", "evening_time"}


class PreferenceError(ValueError):
    pass


def validate(key: str, value) -> str:
    kind = TYPES.get(key)
    if kind is None:
        raise PreferenceError(f"Unknown preference '{key}'. Known: {sorted(TYPES)}")
    v = str(value).strip()
    try:
        if kind == "hhmm":
            t = parse_hhmm(v)
            return f"{t.hour:02d}:{t.minute:02d}"
        if kind == "tz":
            ZoneInfo(v)
            return v
        if kind == "bool":
            if v.lower() in ("true", "yes", "on", "1"):
                return "true"
            if v.lower() in ("false", "no", "off", "0"):
                return "false"
            raise ValueError
        if kind == "weekdays":
            days = [d.strip()[:3].title() for d in v.split(",") if d.strip()]
            if not days or any(d not in WEEKDAYS for d in days):
                raise ValueError
            return ",".join(days)
        typ, lo, hi = kind.split(":")
        num = float(v)
        if typ == "int" and num != int(num):
            raise ValueError
        if not float(lo) <= num <= float(hi):
            raise PreferenceError(f"{key} must be between {lo} and {hi}")
        return str(int(num)) if typ == "int" else str(num)
    except PreferenceError:
        raise
    except (ValueError, ZoneInfoNotFoundError):
        raise PreferenceError(f"Invalid value '{value}' for {key} (expected {kind})") from None


def all_prefs(user: User) -> dict[str, str]:
    p = dict(PLANNING_DEFAULTS) | dict(NOTIFICATION_DEFAULTS)
    p |= {k: str(v) for k, v in (user.planning_preferences or {}).items() if k in TYPES}
    p |= {k: str(v) for k, v in (user.notification_preferences or {}).items() if k in TYPES}
    p |= {"timezone": user.timezone, "morning_time": user.morning_time, "evening_time": user.evening_time}
    return p


def update(db: Session, user: User, key: str, value, reason: str | None = None, actor: str = "user") -> dict:
    clean = validate(key, value)
    previous = all_prefs(user).get(key)
    if key in USER_COLUMNS:
        setattr(user, key, clean)
    elif key in PLANNING_DEFAULTS:
        user.planning_preferences = {**(user.planning_preferences or {}), key: clean}
    else:
        user.notification_preferences = {**(user.notification_preferences or {}), key: clean}
    audit(db, user.id, "update_preference", "Preference", key, {"value": previous}, {"value": clean}, reason, actor=actor)
    return {"key": key, "value": clean, "previous": previous}


def is_workday(user: User, d) -> bool:
    return WEEKDAYS[d.weekday()] in all_prefs(user)["workdays"].split(",")
