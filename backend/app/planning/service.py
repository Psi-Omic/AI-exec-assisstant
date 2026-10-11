"""Daily planning, time blocks, evening review and rescheduling for one user."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..calendar.provider import provider_for
from ..models import DailyLog, Task, TimeBlock, User
from ..services import clock, entitlements, preferences
from ..services.audit import jsonable, track
from ..tasks.service import CLOSED, OPEN, TaskService, ToolError
from .planner import Busy, PlanRequest, overlaps, plan_day


class PlanningService:
    def __init__(self, db: Session, user: User, actor: str = "user"):
        self.db = db
        self.user = user
        self.actor = actor
        self.tasks = TaskService(db, user, actor)
        self.tz = ZoneInfo(user.timezone)
        self.calendar = provider_for(db, user)

    def today(self) -> date:
        return clock.now_in(self.user.timezone).date()

    def day_bounds(self, d: date) -> tuple[datetime, datetime]:
        s = datetime.combine(d, datetime.min.time(), tzinfo=self.tz)
        return s, s + timedelta(days=1)

    def as_dt(self, v) -> datetime:
        if isinstance(v, datetime):
            return v.replace(tzinfo=self.tz) if v.tzinfo is None else v.astimezone(self.tz)
        try:
            dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            raise ToolError(f"Invalid datetime '{v}'; use ISO 8601") from None
        return dt.replace(tzinfo=self.tz) if dt.tzinfo is None else dt.astimezone(self.tz)

    # ------------------------------------------------------------- snapshot
    def busy_for_day(self, d: date, exclude_task_ids: set | None = None) -> tuple[list[Busy], list[str]]:
        s, e = self.day_bounds(d)
        notes, busy = [], []
        events = self.calendar.get_events(s, e)
        if self.calendar.last_synced() is None:
            notes.append("No calendar synced yet - the plan cannot account for meetings.")
        for ev in events:
            if ev.all_day:
                notes.append(f"All-day: {ev.title}")
            elif ev.busy:
                busy.append(Busy(ev.start, ev.end, ev.title, "event"))
        for b in self.db.scalars(select(TimeBlock).where(TimeBlock.user_id == self.user.id, TimeBlock.date == d,
                                                         TimeBlock.status == "Planned")):
            if exclude_task_ids and b.task_id in exclude_task_ids:
                continue
            t = self.db.get(Task, b.task_id)
            busy.append(Busy(b.start.astimezone(self.tz), b.end.astimezone(self.tz),
                             f"{self.tasks.ref(t)} block" if t else "block", "block"))
        return sorted(busy, key=lambda x: x.start), notes

    def conflicts(self, d: date) -> list[dict]:
        s, e = self.day_bounds(d)
        evs = [x for x in self.calendar.get_events(s, e) if x.busy and not x.all_day]
        out = []
        for i, a in enumerate(evs):
            for b in evs[i + 1:]:
                if overlaps((a.start, a.end), (b.start, b.end)):
                    out.append({"a": a.title, "b": b.title, "from": max(a.start, b.start).isoformat(),
                                "to": min(a.end, b.end).isoformat()})
        return out

    def block_dict(self, b: TimeBlock) -> dict:
        t = self.db.get(Task, b.task_id)
        return {"id": str(b.id), "task_id": str(b.task_id), "task_ref": self.tasks.ref(t) if t else None,
                "title": t.title if t else None, "date": b.date.isoformat(), "start": b.start.astimezone(self.tz).isoformat(),
                "end": b.end.astimezone(self.tz).isoformat(), "status": b.status}

    def get_today(self, d: date | None = None) -> dict:
        d = d or self.today()
        ts = self.tasks
        open_tasks = self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status.in_(OPEN))).all()
        s, e = self.day_bounds(d)
        events = [x.as_dict() for x in self.calendar.get_events(s, e)]
        week_end = d + timedelta(days=7)
        overdue = [t for t in open_tasks if t.deadline and t.deadline < d]
        due = sorted([t for t in open_tasks if t.deadline and d <= t.deadline <= week_end], key=lambda t: t.deadline)
        blocks = self.db.scalars(select(TimeBlock).where(TimeBlock.user_id == self.user.id, TimeBlock.date == d,
                                                         TimeBlock.status != "Cancelled").order_by(TimeBlock.start)).all()
        logs = self.db.scalars(select(DailyLog).where(DailyLog.user_id == self.user.id, DailyLog.date == d)).all()
        pro_conflicts = entitlements.has_feature(self.db, self.user, "calendar_conflicts")
        return {
            "date": d.isoformat(), "weekday": d.strftime("%A"), "timezone": self.user.timezone,
            "calendar": {"provider": self.calendar.name, "last_synced": jsonable(self.calendar.last_synced()),
                         "events": events},
            "counts": {"open": len(open_tasks), "overdue": len(overdue), "due_this_week": len(due),
                       "meetings": sum(1 for x in events if not x["all_day"])},
            "overdue": [ts.task_dict(t) for t in overdue],
            "due_within_7_days": [ts.task_dict(t) for t in due],
            "high_priority": [ts.task_dict(t) for t in open_tasks if t.priority in ("Critical", "High")],
            "in_progress": [ts.task_dict(t) for t in open_tasks if t.status == "In Progress"],
            "blocked": [ts.task_dict(t) for t in open_tasks if t.status == "Blocked" or ts.open_dependencies(t)],
            "planned_for_day": [ts.task_dict(t) for t in open_tasks if t.planned_date == d],
            "time_blocks": [self.block_dict(b) for b in blocks],
            "daily_log": [ts.log_dict(r) for r in logs],
            "conflicts": self.conflicts(d) if pro_conflicts else None,
        }

    # ------------------------------------------------------------- planning
    def propose(self, day: date | None, selections: list[dict]) -> dict:
        d = day or self.today()
        if not selections:
            raise ToolError("Select at least one task to plan")
        cap = entitlements.limit(self.db, self.user, "plan_tasks_per_day")
        if len(selections) > cap:
            raise ApiError(403, "limit_reached", f"Your plan can schedule up to {cap} tasks per day.",
                           limit="plan_tasks_per_day", cap=cap)
        reqs = []
        for sel in selections:
            t = self.tasks.task(sel["task"])
            if t.status in CLOSED:
                raise ToolError(f"{self.tasks.ref(t)} is already {t.status}")
            minutes = sel.get("minutes")
            if minutes is None and sel.get("hours") is not None:
                minutes = round(float(sel["hours"]) * 60)
            if minutes is None:
                if t.estimate_minutes:
                    minutes = round(t.estimate_minutes * (1 - (t.percent_complete or 0) / 100))
                else:
                    raise ToolError(f"How long should {self.tasks.ref(t)} ({t.title}) get? No estimate on file.")
            blocked_by = [self.tasks.ref(x) for x in self.tasks.open_dependencies(t)] + (["status=Blocked"] if t.status == "Blocked" else [])
            reqs.append(PlanRequest(str(t.id), t.title, int(minutes), sel.get("target") or t.target, t.deadline,
                                    t.priority, True, blocked_by))
        busy, notes = self.busy_for_day(d, {self.tasks.task(s["task"]).id for s in selections})
        now = clock.now_in(self.user.timezone) if d == self.today() else None
        result = plan_day(d, self.tz, preferences.all_prefs(self.user), busy, reqs, now=now)
        out = result.to_dict()
        refs = {str(self.tasks.task(s["task"]).id): self.tasks.ref(self.tasks.task(s["task"])) for s in selections}
        for b in out["blocks"]:
            b["task_ref"] = refs.get(b["task_id"])
        for u in out["unscheduled"]:
            u["task_ref"] = refs.get(u["task_id"])
        out["notes"] = notes + out["notes"]
        if not preferences.is_workday(self.user, d):
            out["notes"].append(f"{d:%A} is not in your configured workdays.")
        return out

    def create_time_block(self, task_ref, start, end, reason: str | None = None) -> dict:
        t = self.tasks.task(task_ref)
        s, e = self.as_dt(start), self.as_dt(end)
        if e <= s:
            raise ToolError("Block end must be after start")
        if s.date() != e.date():
            raise ToolError("A time block must start and end on the same day")
        busy, _ = self.busy_for_day(s.date())
        clashes = [b for b in busy if b.kind != "lunch" and overlaps((s, e), (b.start, b.end))]
        if clashes:
            return {"status": "conflict", "conflicts": [{"label": c.label, "start": c.start.isoformat(),
                                                         "end": c.end.isoformat()} for c in clashes]}
        b = TimeBlock(user_id=self.user.id, task_id=t.id, date=s.date(), start=s, end=e, status="Planned")
        self.db.add(b)
        self.db.flush()
        self.tasks.audit("create", "TimeBlock", b.id, None, {"task": self.tasks.ref(t), "start": s, "end": e}, reason)
        self._sync_task_plan(t, s.date())
        return {"status": "created", "block": self.block_dict(b)}

    def _sync_task_plan(self, t: Task, d: date) -> None:
        blocks = self.db.scalars(select(TimeBlock).where(TimeBlock.task_id == t.id, TimeBlock.date == d,
                                                         TimeBlock.status == "Planned").order_by(TimeBlock.start)).all()
        if blocks:
            t.planned_date, t.planned_start, t.planned_end = d, blocks[0].start, blocks[-1].end
            if t.status == "Not Started":
                t.status = "Planned"
        else:
            t.planned_start = t.planned_end = None
        self.db.flush()

    def set_block_status(self, t: Task, d: date, status: str, only: str = "Planned", reason: str | None = None) -> int:
        n = 0
        for b in self.db.scalars(select(TimeBlock).where(TimeBlock.task_id == t.id, TimeBlock.date == d,
                                                         TimeBlock.status == only)):
            b.status = status
            self.tasks.audit("update", "TimeBlock", b.id, {"status": only}, {"status": status}, reason)
            n += 1
        self.db.flush()
        return n

    def apply_plan(self, plan: dict, reason: str = "user confirmed daily plan") -> dict:
        d = date.fromisoformat(plan["date"])
        blocks = plan.get("blocks") or []
        for tid in {b["task_id"] for b in blocks}:
            self.set_block_status(self.tasks.task(tid), d, "Cancelled", reason="replaced by new plan")
        created, conflicts = [], []
        for b in blocks:
            r = self.create_time_block(b["task_id"], b["start"], b["end"], reason)
            (created if r["status"] == "created" else conflicts).append(r)
        by_task: dict[str, list[dict]] = {}
        for b in blocks:
            by_task.setdefault(b["task_id"], []).append(b)
        for tid, bl in by_task.items():
            mins = sum(int(x["minutes"]) for x in bl)
            times = ", ".join(f"{self.as_dt(x['start']):%H:%M}-{self.as_dt(x['end']):%H:%M}" for x in bl)
            target = bl[0].get("target")
            self.tasks.log_daily_update(self.tasks.task(tid), d, planned_target=f"{mins // 60}h{mins % 60:02d} ({times})"
                                        + (f" - target: {target}" if target else ""), status="Planned", reason=reason)
        return {"status": "applied", "blocks_created": len(created), "conflicts": conflicts}

    # ------------------------------------------------------- review / reschedule
    def unfinished_for_day(self, d: date) -> list[Task]:
        ids = {r.task_id for r in self.db.scalars(select(DailyLog).where(DailyLog.user_id == self.user.id, DailyLog.date == d))}
        ids |= {b.task_id for b in self.db.scalars(select(TimeBlock).where(TimeBlock.user_id == self.user.id,
                                                                            TimeBlock.date == d, TimeBlock.status == "Planned"))}
        tasks = [self.db.get(Task, i) for i in ids]
        return sorted([t for t in tasks if t and t.status in OPEN], key=lambda t: t.seq)

    def next_workday(self, d: date) -> date:
        n = d + timedelta(days=1)
        for _ in range(7):
            if preferences.is_workday(self.user, n):
                return n
            n += timedelta(days=1)
        return d + timedelta(days=1)

    def propose_reschedule(self, d: date | None = None) -> dict:
        d = d or self.today()
        nxt = self.next_workday(d)
        items = []
        for t in self.unfinished_for_day(d):
            rem = round(t.estimate_minutes * (1 - (t.percent_complete or 0) / 100)) if t.estimate_minutes else None
            item = {"task": self.tasks.ref(t), "title": t.title, "percent_complete": t.percent_complete,
                    "remaining_minutes_estimate": rem, "suggested_date": nxt.isoformat(), "deadline": jsonable(t.deadline)}
            if t.deadline and nxt > t.deadline:
                item["warning"] = "Suggested date is after the hard deadline - discuss with the user."
            items.append(item)
        return {"suggestion_type": "AI suggestion (not yet applied)", "from_date": d.isoformat(), "items": items}

    def apply_reschedule(self, task_refs: list[str], new_date: date, from_date: date | None = None,
                         reason: str = "user approved reschedule") -> dict:
        fd = from_date or self.today()
        out = []
        for ref in task_refs:
            t = self.tasks.task(ref)
            missed = self.set_block_status(t, fd, "Missed", reason=reason)
            before = {"planned_date": jsonable(t.planned_date)}
            t.planned_date, t.planned_start, t.planned_end = new_date, None, None  # the deadline is never touched
            self.db.flush()
            self.tasks.audit("reschedule", "Task", t.id, before, {"planned_date": new_date.isoformat()}, reason)
            item = {"task": self.tasks.ref(t), "planned_date": new_date.isoformat(), "blocks_marked_missed": missed,
                    "deadline_unchanged": jsonable(t.deadline)}
            if t.deadline and new_date > t.deadline:
                item["warning"] = "Now planned after its hard deadline (deadline NOT changed)."
            out.append(item)
        return {"status": "rescheduled", "items": out}

    def record_review(self, d: date | None, entries: list[dict]) -> dict:
        d = d or self.today()
        status_map = {"completed": "Completed", "partial": "In Progress", "blocked": "Blocked", "cancelled": "Cancelled"}
        results = []
        for e in entries:
            t = self.tasks.task(e["task"])
            outcome = e["outcome"]
            new_status = status_map.get(outcome) or ("Not Started" if t.status == "Planned" else t.status)
            effort = e.get("effort_minutes")
            self.tasks.log_daily_update(t, d, actual_result=e.get("actual_result") or outcome.replace("_", " "),
                                        effort_minutes=effort, status=new_status, blocker=e.get("blocker"),
                                        next_action=e.get("next_action"), notes=e.get("notes"), reason="evening review")
            changes: dict = {"status": new_status}
            if outcome == "completed":
                changes["percent_complete"] = 100
            elif e.get("percent_complete") is not None:
                changes["percent_complete"] = int(e["percent_complete"])
            if effort:
                changes["actual_minutes"] = (t.actual_minutes or 0) + int(effort)
            if e.get("blocker"):
                changes["blocker"] = e["blocker"]
            if e.get("next_action"):
                changes["next_action"] = e["next_action"]
            res = self.tasks.update_task(t, changes, reason="evening review")
            self.set_block_status(t, d, "Missed" if outcome == "not_started" else "Done", reason="evening review")
            results.append(res["task"])
        track(self.db, self.user.id, "evening_review_completed", tasks=len(entries), via=self.actor)
        return {"status": "recorded", "tasks": results, "reschedule_proposal": self.propose_reschedule(d)}
