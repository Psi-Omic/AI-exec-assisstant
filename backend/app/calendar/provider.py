"""Calendar provider abstraction (spec section 16).

First provider: the phone's calendar (Google / Outlook / Samsung accounts already on the device),
uploaded by the Android app to POST /calendar/sync and stored per user. Server-side Google or
Microsoft providers can implement the same interface later.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session

from ..models import CalendarEvent, User
from ..services import clock


@dataclass
class Event:
    event_id: str
    title: str
    start: datetime
    end: datetime
    attendees: list[str] = field(default_factory=list)
    location: str = ""
    description: str = ""
    all_day: bool = False
    busy: bool = True

    def as_dict(self) -> dict:
        return {"event_id": self.event_id, "title": self.title, "start": self.start.isoformat(),
                "end": self.end.isoformat(), "attendees": self.attendees, "location": self.location,
                "all_day": self.all_day, "busy": self.busy}


class CalendarProvider(Protocol):
    name: str

    def get_events(self, start: datetime, end: datetime) -> list[Event]: ...
    def get_event(self, event_id: str) -> Event | None: ...
    def get_attendees(self, event_id: str) -> list[str]: ...


class DeviceSyncedCalendarProvider:
    name = "device"

    def __init__(self, db: Session, user: User):
        self.db = db
        self.user = user
        self.tz = ZoneInfo(user.timezone)

    def _to_event(self, r: CalendarEvent) -> Event:
        return Event(r.external_id, r.title, r.start.astimezone(self.tz), r.end.astimezone(self.tz), list(r.attendees or []),
                     r.location or "", r.description or "", r.all_day, r.busy)

    def get_events(self, start: datetime, end: datetime) -> list[Event]:
        rows = self.db.scalars(select(CalendarEvent).where(
            CalendarEvent.user_id == self.user.id, CalendarEvent.start < end, CalendarEvent.end > start)
            .order_by(CalendarEvent.start)).all()
        return [self._to_event(r) for r in rows]

    def get_event(self, event_id: str) -> Event | None:
        r = self.db.scalar(select(CalendarEvent).where(CalendarEvent.user_id == self.user.id,
                                                       CalendarEvent.external_id == event_id))
        return self._to_event(r) if r else None

    def get_attendees(self, event_id: str) -> list[str]:
        e = self.get_event(event_id)
        return e.attendees if e else []

    def last_synced(self) -> datetime | None:
        return self.db.scalar(select(CalendarEvent.synced_at).where(CalendarEvent.user_id == self.user.id)
                              .order_by(CalendarEvent.synced_at.desc()).limit(1))

    def replace_window(self, window_start: datetime, window_end: datetime, events: list[Event]) -> int:
        """Authoritative upload from the device: events in the window not re-sent are removed."""
        ids = [e.event_id[:200] for e in events]
        self.db.execute(delete(CalendarEvent).where(
            CalendarEvent.user_id == self.user.id, CalendarEvent.provider == self.name,
            or_(and_(CalendarEvent.start >= window_start, CalendarEvent.start < window_end),
                CalendarEvent.external_id.in_(ids))))
        now = clock.utcnow()
        seen = set()
        for e in events:
            if e.event_id in seen:
                continue
            seen.add(e.event_id)
            self.db.add(CalendarEvent(user_id=self.user.id, provider=self.name, external_id=e.event_id[:200],
                                      title=(e.title or "(untitled)")[:300], start=e.start, end=e.end,
                                      all_day=e.all_day, busy=e.busy, location=(e.location or None) and e.location[:300],
                                      attendees=e.attendees[:50], description=(e.description or "")[:2000] or None,
                                      synced_at=now))
        self.db.flush()
        return len(seen)


def provider_for(db: Session, user: User) -> CalendarProvider:
    return DeviceSyncedCalendarProvider(db, user)
