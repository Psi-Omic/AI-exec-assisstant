"""Meetings and the meeting context engine (spec sections 3.5 and 16).

MeetingContextProvider: find_related_projects / find_related_tasks / find_previous_notes /
find_documents / generate_brief. Every line of a brief comes from stored records and carries a
reference; preparation suggestions are derived mechanically from those records and labelled as
suggestions. If nothing relevant exists, the brief says so - nothing is invented.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calendar.provider import provider_for
from ..documents.service import DocumentService
from ..models import Meeting, Project, Task, User
from ..planning.timeutil import fmt_date
from ..services import clock
from ..services.audit import jsonable, track
from ..tasks.service import CLOSED, TaskService, ToolError, norm, tokens

PREFIX = r"^\s*(?:\[[^\]]*\]\s*)?[-*]?\s*"
DECISION_RE = re.compile(PREFIX + r"(decision|decided|agreed)\s*[:\-]\s*(.+)$", re.I)
ACTION_RE = re.compile(PREFIX + r"(action|todo|ai|follow[- ]?up)\s*[:\-]\s*(.+)$", re.I)
GENERIC = {"meeting", "call", "sync", "weekly", "catch", "up", "review", "discussion", "with"}


def _recency(dt: datetime | None, now: datetime) -> float:
    if not dt:
        return 0.0
    return max(0.0, 1.0 - abs((now - dt).total_seconds()) / 86400 / 60)


class MeetingService:
    def __init__(self, db: Session, user: User, actor: str = "user"):
        self.db, self.user, self.actor = db, user, actor
        self.tasks = TaskService(db, user, actor)
        self.tz = ZoneInfo(user.timezone)

    def meeting(self, ref) -> Meeting:
        m = self.tasks._get_scoped(Meeting, ref, "M")
        if m is None:
            m = self.db.scalar(select(Meeting).where(Meeting.user_id == self.user.id, Meeting.calendar_event_id == str(ref)))
        if m is None:
            if self.actor == "assistant":
                raise ToolError(f"No meeting {ref}")
            from ..api.errors import not_found
            raise not_found("meeting")
        return m

    def sync(self, start: datetime, end: datetime) -> list[Meeting]:
        events = provider_for(self.db, self.user).get_events(start, end)
        existing = {m.calendar_event_id: m for m in self.db.scalars(select(Meeting).where(Meeting.user_id == self.user.id))}
        out = []
        for ev in events:
            if ev.all_day:
                continue
            m = existing.get(ev.event_id)
            if m:
                m.title, m.start, m.end, m.attendees, m.location = ev.title, ev.start, ev.end, ev.attendees, ev.location or None
            else:
                m = Meeting(user_id=self.user.id, seq=self.tasks.next_seq(Meeting), calendar_event_id=ev.event_id, title=ev.title,
                            start=ev.start, end=ev.end, attendees=ev.attendees, location=ev.location or None,
                            project_id=self._guess_project(ev.title + " " + ev.description))
                self.db.add(m)
                self.db.flush()  # next_seq reads max(seq) from the database
            out.append(m)
        self.db.flush()
        return out

    def _guess_project(self, text: str):
        tt = tokens(text)
        hits = [p for p in self.db.scalars(select(Project).where(Project.user_id == self.user.id, Project.status == "Active"))
                if (tokens(p.name) - {"project"}) and (tokens(p.name) - {"project"}) <= tt]
        return hits[0].id if len(hits) == 1 else None

    def upcoming(self, hours: int = 24) -> list[Meeting]:
        now = clock.utcnow()
        return self.db.scalars(select(Meeting).where(Meeting.user_id == self.user.id, Meeting.start >= now,
                                                     Meeting.start <= now + timedelta(hours=hours))
                               .order_by(Meeting.start)).all()

    def add_notes(self, m: Meeting, notes: str | None = None, project: str | None = None,
                  follow_up_status: str | None = None, reason: str | None = None) -> Meeting:
        before = {"notes": m.notes, "project_id": jsonable(m.project_id), "follow_up_status": m.follow_up_status}
        if notes:
            today = clock.now_in(self.user.timezone).date()
            m.notes = ((m.notes or "") + f"\n[{today}] " + notes.strip()).strip()
        if project:
            m.project_id = self.tasks.project(project).id
        if follow_up_status:
            m.follow_up_status = follow_up_status
        self.db.flush()
        self.tasks.audit("update", "Meeting", m.id, before,
                         {"notes": m.notes, "project_id": jsonable(m.project_id), "follow_up_status": m.follow_up_status}, reason)
        return m

    def as_dict(self, m: Meeting) -> dict:
        return {"id": str(m.id), "ref": f"M-{m.seq}", "title": m.title, "start": m.start.astimezone(self.tz).isoformat(),
                "end": m.end.astimezone(self.tz).isoformat(), "attendees": m.attendees, "location": m.location,
                "project_id": str(m.project_id) if m.project_id else None, "follow_up_status": m.follow_up_status,
                "has_brief": bool(m.briefing), "notes": m.notes}

    # ------------------------------------------------ MeetingContextProvider
    def find_related_projects(self, m: Meeting, topic: set[str]) -> list[Project]:
        projects = self.db.scalars(select(Project).where(Project.user_id == self.user.id, Project.status != "Cancelled")).all()
        out = [p for p in projects if p.id == m.project_id]
        for p in projects:
            pt = tokens(p.name) - {"project"}
            if p not in out and pt and pt <= (topic | tokens(m.title)):
                out.append(p)
        return out

    def find_related_tasks(self, topic: set[str], project_ids: set) -> list[Task]:
        now = clock.utcnow()
        scored = []
        for t in self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status.notin_(CLOSED))):
            overlap = len(topic & tokens(" ".join(filter(None, [t.title, t.description]))))
            score = (3 if t.project_id in project_ids else 0) + overlap
            if score > 0:
                scored.append((score + _recency(t.updated_at, now), t))
        scored.sort(key=lambda x: -x[0])
        return [t for _, t in scored[:8]]

    def find_previous_notes(self, m: Meeting, topic: set[str], project_ids: set) -> list[Meeting]:
        now = clock.utcnow()
        people = {a.lower() for a in m.attendees or []}
        scored = []
        for o in self.db.scalars(select(Meeting).where(Meeting.user_id == self.user.id, Meeting.start < m.start,
                                                       Meeting.id != m.id)):
            score = 0.0
            if norm(o.title) == norm(m.title):
                score += 3
            score += len(topic & tokens(o.title))
            if o.project_id and o.project_id in project_ids:
                score += 2
            if people and {a.lower() for a in o.attendees or []} & people:
                score += 1
            if score > 0 and o.notes:
                scored.append((score + _recency(o.start, now), o))
        scored.sort(key=lambda x: -x[0])
        return [o for _, o in scored[:3]]

    def find_documents(self, topic: set[str], project_ids: set) -> list:
        ds = DocumentService(self.db, self.user, self.actor)
        seen, out = set(), []
        for pid in project_ids:
            for d in ds.search(project_id=pid, limit=5):
                if d.id not in seen:
                    seen.add(d.id)
                    out.append(d)
        if topic:
            for d in ds.search(query=" ".join(sorted(topic)), limit=5):
                if d.id not in seen:
                    seen.add(d.id)
                    out.append(d)
        return out

    def generate_brief(self, ref) -> dict:
        m = self.meeting(ref)
        topic = tokens(m.title) - GENERIC
        projects = self.find_related_projects(m, topic)
        pids = {p.id for p in projects}
        tasks = self.find_related_tasks(topic, pids)
        prev = self.find_previous_notes(m, topic, pids)
        docs = self.find_documents(topic, pids)
        decisions, actions = [], []
        for o in prev:
            for line in (o.notes or "").splitlines():
                if (d := DECISION_RE.match(line)):
                    decisions.append({"text": d.group(2).strip(), "source": f"M-{o.seq}"})
                elif (a := ACTION_RE.match(line)):
                    actions.append({"text": a.group(2).strip(), "source": f"M-{o.seq}"})
        today = clock.now_in(self.user.timezone).date()
        prep = []
        for t in tasks:
            r = self.tasks.ref(t)
            if t.status == "Blocked" or self.tasks.open_dependencies(t):
                prep.append(f"Raise the blocker on {r} ({t.title})")
            elif t.deadline and t.deadline < today:
                prep.append(f"Be ready with a status update on overdue {r} ({t.title})")
            elif t.deadline and t.deadline <= today + timedelta(days=3):
                prep.append(f"Confirm the path to the {fmt_date(t.deadline)} deadline for {r}")
        for a in actions:
            prep.append(f"Check the earlier action item: {a['text']} [{a['source']}]")

        start, end = m.start.astimezone(self.tz), m.end.astimezone(self.tz)
        lines = [f"{m.title} - {fmt_date(start.date())} {start:%H:%M}-{end:%H:%M}"]
        if m.attendees:
            lines.append("With: " + ", ".join(m.attendees[:10]))
        if m.location:
            lines.append(f"Where: {m.location}")
        found = bool(projects or tasks or prev or docs)
        if not found:
            lines.append("No related projects, tasks, previous meeting notes or documents were found in your records. "
                         "Purpose and agenda are unknown.")
        else:
            if projects:
                lines.append("Project: " + ", ".join(f"{p.name} [P-{p.seq}]" for p in projects))
            if tasks:
                lines.append("Relevant active tasks:")
                for t in tasks[:5]:
                    due = f", due {fmt_date(t.deadline)}" if t.deadline else ""
                    lines.append(f"  - {t.title} - {t.status}, {t.percent_complete}%{due} [{self.tasks.ref(t)}]")
            if decisions:
                lines.append("Previous decisions:")
                lines += [f"  - {d['text']} [{d['source']}]" for d in decisions[:5]]
            if actions:
                lines.append("Unresolved action items from earlier meetings:")
                lines += [f"  - {a['text']} [{a['source']}]" for a in actions[:5]]
            if prev and not (decisions or actions):
                lines.append("Previous related meetings: " + ", ".join(f"{o.title} {fmt_date(o.start.date())} [M-{o.seq}]" for o in prev))
            if docs:
                lines.append("Documents:")
                lines += [f"  - {d.title} ({d.path_or_url})" for d in docs[:5]]
            if prep:
                lines.append("Suggested preparation (derived from the records above):")
                lines += [f"  - {p}" for p in prep[:5]]
            if actions or tasks:
                agenda = [f"Status of {self.tasks.ref(t)}" for t in tasks[:3]] + [f"Follow up: {a['text']}" for a in actions[:2]]
                lines.append("Suggested agenda (from your open items): " + "; ".join(agenda))
        brief = "\n".join(lines)
        m.briefing = brief
        self.db.flush()
        track(self.db, self.user.id, "meeting_brief_generated", found_context=found)
        return {
            "meeting": self.as_dict(m), "found_context": found,
            "facts": {"projects": [{"ref": f"P-{p.seq}", "name": p.name} for p in projects],
                      "tasks": [self.tasks.task_dict(t) for t in tasks],
                      "previous_meetings": [{"ref": f"M-{o.seq}", "title": o.title, "start": o.start.isoformat()} for o in prev],
                      "decisions": decisions, "unresolved_actions": actions,
                      "documents": [DocumentService(self.db, self.user).as_dict(d) for d in docs]},
            "suggestions": {"preparation": prep, "label": "Suggestions derived from the records above"},
            "brief": brief,
        }
