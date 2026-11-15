"""Server-side notification decisions (spec section 17).

The device pulls GET /notifications/pending. Each notification is returned at most once (dedup
key stored in sent_notifications), quiet hours are respected, and nothing repeats if the user does
not respond. `next_check_at` tells the device when it should next ask.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..models import Reminder, SentNotification, Task, User
from ..meetings.service import MeetingService
from ..planning.timeutil import at, fmt_date, in_quiet_hours, quiet_hours_end
from ..planning.workflows import Workflows
from ..services import clock, entitlements, preferences
from ..tasks.service import OPEN

PROMPT_WINDOW = timedelta(hours=3)


class NotificationEngine:
    def __init__(self, db: Session, user: User):
        self.db, self.user = db, user
        self.tz = ZoneInfo(user.timezone)

    def _claim(self, key: str, kind: str) -> bool:
        res = self.db.execute(insert(SentNotification).values(user_id=self.user.id, key=key[:200], kind=kind)
                              .on_conflict_do_nothing(index_elements=["user_id", "key"]).returning(SentNotification.id))
        return res.first() is not None  # rowcount is not reliable for ORM-enabled inserts

    def _was_sent(self, key: str) -> bool:
        return self.db.scalar(select(SentNotification.id).where(SentNotification.user_id == self.user.id,
                                                                SentNotification.key == key)) is not None

    def pending(self, now: datetime | None = None) -> dict:
        now = (now or clock.utcnow()).astimezone(self.tz)
        p = preferences.all_prefs(self.user)
        today = now.date()
        out: list[dict] = []
        quiet = in_quiet_hours(now, p["quiet_start"], p["quiet_end"])
        workday = self._checkin_day(today, p)
        pro_routines = entitlements.has_feature(self.db, self.user, "ai_routines")
        wf = Workflows(self.db, self.user)

        def add(kind: str, key: str, title: str, body: str, reply: bool = False, at: datetime | None = None,
                subject: str | None = None):
            if self._claim(key, kind):
                out.append({"kind": kind, "key": key, "title": title, "body": body, "reply_enabled": reply,
                            # meetings: start time, so the phone can merge this with its own on-device reminder
                            "at": at.isoformat() if at else None, "subject": subject})

        if not quiet:
            m_at = at(today, self.user.morning_time, self.tz)
            if p["morning_enabled"] == "true" and workday and m_at <= now < m_at + PROMPT_WINDOW \
                    and not self._was_sent(f"morning:{today}"):
                # Wake-up check: the app shows "I'm up" (spoken briefing via POST /ai/briefing) and "Not yet"
                # (asks again in 15 minutes, handled on the phone).
                add("morning", f"morning:{today}", "Good morning! Are you up?",
                    "Tap I'm up and I'll talk you through today's tasks and meetings.")
                if p["deadline_reminders"] == "true":
                    for t in self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status.in_(OPEN),
                                                                Task.deadline.in_([today, today + timedelta(days=1)]))):
                        when = "today" if t.deadline == today else "tomorrow"
                        add("deadline", f"deadline:{t.id}:{t.deadline}", f"Due {when}", f"{t.title} [T-{t.seq}] is due {when}.")
                if p["overdue_reminders"] == "true":
                    for t in self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status.in_(OPEN),
                                                                Task.deadline < today)):
                        # at most every 3 days per task
                        add("overdue", f"overdue:{t.id}:{today.toordinal() // 3}", "Overdue",
                            f"{t.title} [T-{t.seq}] was due {fmt_date(t.deadline)}.")

            e_at = at(today, self.user.evening_time, self.tz)
            if p["evening_enabled"] == "true" and workday and e_at <= now < e_at + PROMPT_WINDOW \
                    and not self._was_sent(f"evening:{today}"):
                # Evening check-in: the app shows "Let's review" (spoken recap via POST /ai/evening-briefing, then
                # the assistant listens) and "Later".
                add("evening", f"evening:{today}", "How did today go?",
                    "Tap Let's review and I'll recap what you finished and what's left for tomorrow.")

            lead = int(p["meeting_reminder_minutes"])
            if lead > 0:
                ms = MeetingService(self.db, self.user)
                ms.sync(now - timedelta(hours=1), now + timedelta(hours=12))
                for m in ms.upcoming(12):
                    start = m.start.astimezone(self.tz)
                    if start > now + timedelta(minutes=lead):
                        continue
                    key = f"meeting:{m.id}:{start.isoformat()}"
                    if self._was_sent(key):
                        continue
                    mins = max(0, int((start - now).total_seconds() // 60))
                    if entitlements.has_feature(self.db, self.user, "meeting_brief"):
                        body = ms.generate_brief(m.id)["brief"]
                    else:
                        body = f"{m.title} at {start:%H:%M}" + (f" ({m.location})" if m.location else "")
                    add("meeting", key, f"Meeting in {mins} min", body, at=start, subject=m.title)

            for r in self.db.scalars(select(Reminder).where(Reminder.user_id == self.user.id, Reminder.status == "pending",
                                                            Reminder.due_at <= now)):
                add("reminder", f"reminder:{r.id}", "Reminder", r.message)
                r.status = "sent"
        self.db.flush()
        return {"notifications": out, "next_check_at": self.next_check(now).isoformat(),
                # exact times of the next check-ins: the phone sets its own alarms for these, so the check-in
                # appears on time even if background work is delayed or the server is asleep
                "routines": {k: (t.isoformat() if t else None) for k, t in self.next_routines(now, p).items()}}

    def _checkin_day(self, d, p) -> bool:
        return p.get("checkins_every_day", "true") == "true" or preferences.is_workday(self.user, d)

    def next_routines(self, now: datetime, p: dict) -> dict:
        out = {}
        for kind, hhmm in (("morning", self.user.morning_time), ("evening", self.user.evening_time)):
            out[kind] = None
            if p[f"{kind}_enabled"] != "true":
                continue
            for offset in range(8):
                d = now.date() + timedelta(days=offset)
                t = at(d, hhmm, self.tz)
                if t > now and self._checkin_day(d, p) and not in_quiet_hours(t, p["quiet_start"], p["quiet_end"]) \
                        and not self._was_sent(f"{kind}:{d}"):
                    out[kind] = t
                    break
        return out

    def next_check(self, now: datetime) -> datetime:
        p = preferences.all_prefs(self.user)
        cands = []
        for offset in range(8):
            d = now.date() + timedelta(days=offset)
            if not self._checkin_day(d, p):
                continue
            for kind, hhmm in (("morning", self.user.morning_time), ("evening", self.user.evening_time)):
                t = at(d, hhmm, self.tz)
                if t > now and not self._was_sent(f"{kind}:{d}"):
                    cands.append(t)
            if cands:
                break
        lead = timedelta(minutes=int(p["meeting_reminder_minutes"]))
        for m in MeetingService(self.db, self.user).upcoming(36):
            t = m.start.astimezone(self.tz) - lead
            if t > now:
                cands.append(t)
                break
        r = self.db.scalar(select(Reminder.due_at).where(Reminder.user_id == self.user.id, Reminder.status == "pending")
                           .order_by(Reminder.due_at).limit(1))
        if r:
            cands.append(max(r.astimezone(self.tz), now + timedelta(minutes=1)))
        nxt = min(cands) if cands else now + timedelta(hours=6)
        nxt = min(nxt, now + timedelta(hours=6))  # calendar may change: never sleep longer than 6h
        return quiet_hours_end(nxt, p["quiet_start"], p["quiet_end"])
