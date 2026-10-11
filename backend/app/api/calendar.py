"""Calendar sync + events, meetings and briefs, documents."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..auth.deps import current_user
from ..calendar.provider import DeviceSyncedCalendarProvider, Event, provider_for
from ..database.session import get_db
from ..documents.service import DocumentService
from ..meetings.service import MeetingService
from ..models import User
from ..planning.timeutil import to_aware
from ..services import clock, entitlements
from ..tasks.service import ToolError
from .errors import ApiError

router = APIRouter(tags=["calendar"])


class EventIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    event_id: str = Field(..., max_length=200)
    title: str = Field("(untitled)", max_length=300)
    start: datetime
    end: datetime
    all_day: bool = False
    busy: bool = True
    location: str | None = Field(None, max_length=300)
    attendees: list[str] = Field(default_factory=list, max_length=100)
    description: str | None = Field(None, max_length=5000)


class SyncIn(BaseModel):
    window_start: datetime
    window_end: datetime
    events: list[EventIn] = Field(default_factory=list, max_length=1000)


class NotesIn(BaseModel):
    notes: str | None = Field(None, max_length=10000)
    project_id: str | None = None
    follow_up_status: str | None = None


class DocumentIn(BaseModel):
    title: str = Field(..., max_length=300)
    path_or_url: str = Field(..., max_length=2000)
    source: str | None = None
    project_id: str | None = None
    tags: list[str] | None = None


@router.post("/calendar/sync")
def calendar_sync(body: SyncIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The device uploads its calendar window (read via CalendarContract). Authoritative for that window."""
    ws, we = to_aware(body.window_start, _tz(user)), to_aware(body.window_end, _tz(user))
    if we <= ws or we - ws > timedelta(days=62):
        raise ApiError(422, "invalid_window", "Sync window must be positive and at most 62 days.")
    prov = DeviceSyncedCalendarProvider(db, user)
    n = prov.replace_window(ws, we, [Event(e.event_id, e.title, to_aware(e.start, _tz(user)), to_aware(e.end, _tz(user)),
                                           e.attendees, e.location or "", e.description or "", e.all_day, e.busy)
                                     for e in body.events if e.end >= e.start])
    MeetingService(db, user).sync(ws, we)
    db.commit()
    return {"status": "ok", "events": n}


def _tz(user: User):
    from zoneinfo import ZoneInfo
    return ZoneInfo(user.timezone)


@router.get("/calendar/events")
def calendar_events(start: datetime | None = None, end: datetime | None = None, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    tz = _tz(user)
    now = clock.now_in(user.timezone)
    s = to_aware(start, tz) if start else now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = entitlements.limit(db, user, "calendar_days_ahead")
    horizon = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days)
    e = min(to_aware(end, tz) if end else horizon, horizon)
    prov = provider_for(db, user)
    return {"events": [x.as_dict() for x in prov.get_events(s, e)] if e > s else [], "window_end": e.isoformat(),
            "days_ahead_allowed": days, "last_synced": prov.last_synced().isoformat() if prov.last_synced() else None}


@router.get("/meetings/upcoming")
def upcoming(hours: int = 48, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ms = MeetingService(db, user)
    return [ms.as_dict(m) for m in ms.upcoming(min(hours, 24 * 14))]


@router.get("/meetings/{meeting_id}/brief")
def meeting_brief(meeting_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    entitlements.require_feature(db, user, "meeting_brief")
    res = MeetingService(db, user).generate_brief(meeting_id)
    db.commit()
    return res


@router.post("/meetings/{meeting_id}/notes")
def meeting_notes(meeting_id: str, body: NotesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ms = MeetingService(db, user)
    try:
        m = ms.add_notes(ms.meeting(meeting_id), body.notes, body.project_id, body.follow_up_status)
    except ToolError as e:
        raise ApiError(422, "rejected", str(e))
    db.commit()
    return ms.as_dict(m)


@router.get("/documents")
def list_documents(q: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    entitlements.require_feature(db, user, "documents")
    ds = DocumentService(db, user)
    return [ds.as_dict(d) for d in ds.search(q, limit=100)]


@router.post("/documents", status_code=201)
def add_document(body: DocumentIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    entitlements.require_feature(db, user, "documents")
    ds = DocumentService(db, user)
    d, _ = ds.register(body.title, body.path_or_url, body.source, body.project_id, body.tags)
    db.commit()
    return ds.as_dict(d)
