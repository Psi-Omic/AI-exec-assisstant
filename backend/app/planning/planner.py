"""Deterministic daily planning algorithm (spec section 8).

Planning inputs are applied in this order:
 1. fixed calendar commitments (hard constraints, never overlapped)
 2. hard deadlines and overdue items
 3. tasks explicitly selected by the user
 4. priority
 5. dependencies and blockers (blocked tasks are not scheduled)
 6. estimated effort
 7. available working hours
 8. user working preferences (work window, lunch, breaks, min block)
 9. buffer for interruptions (never plan 100% of free time)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

PRIORITY_RANK = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
from .timeutil import at

Interval = tuple[datetime, datetime]


@dataclass
class Busy:
    start: datetime
    end: datetime
    label: str
    kind: str = "event"  # event | block | lunch


@dataclass
class PlanRequest:
    task_id: str
    title: str
    minutes: int
    target: str | None = None
    deadline: date | None = None
    priority: str | None = None
    selected: bool = True
    blocked_by: list[str] = field(default_factory=list)


@dataclass
class PlannedBlock:
    task_id: str
    title: str
    start: datetime
    end: datetime
    target: str | None = None

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)

    def to_dict(self) -> dict:
        return {"task_id": self.task_id, "title": self.title, "start": self.start.isoformat(),
                "end": self.end.isoformat(), "minutes": self.minutes, "target": self.target}


@dataclass
class PlanResult:
    day: date
    blocks: list[PlannedBlock]
    fixed: list[Busy]
    unscheduled: list[dict]
    blocked: list[dict]
    free_minutes: int
    capacity_minutes: int
    requested_minutes: int
    notes: list[str]

    @property
    def over_capacity(self) -> bool:
        return self.requested_minutes > self.capacity_minutes or bool(self.unscheduled)

    def to_dict(self) -> dict:
        return {
            "date": self.day.isoformat(),
            "blocks": [b.to_dict() for b in self.blocks],
            "fixed_commitments": [
                {"label": f.label, "start": f.start.isoformat(), "end": f.end.isoformat(), "kind": f.kind}
                for f in self.fixed
            ],
            "unscheduled": self.unscheduled,
            "blocked": self.blocked,
            "free_minutes": self.free_minutes,
            "capacity_minutes": self.capacity_minutes,
            "requested_minutes": self.requested_minutes,
            "over_capacity": self.over_capacity,
            "notes": self.notes,
        }


def _round_up(dt: datetime, minutes: int = 5) -> datetime:
    dt = dt.replace(second=0, microsecond=0)
    extra = (-dt.minute) % minutes
    return dt + timedelta(minutes=extra)


def subtract(intervals: list[Interval], cut: Interval) -> list[Interval]:
    out: list[Interval] = []
    cs, ce = cut
    for s, e in intervals:
        if ce <= s or cs >= e:
            out.append((s, e))
            continue
        if cs > s:
            out.append((s, cs))
        if ce < e:
            out.append((ce, e))
    return out


def sort_key(req: PlanRequest, day: date):
    overdue = req.deadline is not None and req.deadline < day
    return (
        0 if overdue else 1,
        req.deadline or date.max,
        0 if req.selected else 1,
        PRIORITY_RANK.get(req.priority or "Medium", 2),
        req.minutes,
    )


def free_intervals(day: date, tz: ZoneInfo, prefs: dict[str, str], busy: list[Busy],
                   now: datetime | None = None) -> list[Interval]:
    work_start, work_end = at(day, prefs["work_start"], tz), at(day, prefs["work_end"], tz)
    intervals: list[Interval] = [(work_start, work_end)] if work_end > work_start else []
    if now is not None and now.date() == day:
        intervals = subtract(intervals, (work_start - timedelta(days=1), _round_up(now)))
    buf = timedelta(minutes=int(prefs.get("meeting_buffer_minutes", 0)))
    for b in busy:
        pad = buf if b.kind == "event" else timedelta(0)
        intervals = subtract(intervals, (b.start, b.end + pad))
    return sorted(intervals)


def plan_day(day: date, tz: ZoneInfo, prefs: dict[str, str], events: list[Busy],
             requests: list[PlanRequest], now: datetime | None = None) -> PlanResult:
    notes: list[str] = []
    busy = list(events)
    if prefs.get("lunch_start") and prefs.get("lunch_end"):
        ls, le = at(day, prefs["lunch_start"], tz), at(day, prefs["lunch_end"], tz)
        if le > ls:
            busy.append(Busy(ls, le, "Lunch", "lunch"))
    busy.sort(key=lambda b: b.start)

    min_block = int(prefs.get("min_block_minutes", 30))
    brk = timedelta(minutes=int(prefs.get("break_minutes", 10)))
    ratio = float(prefs.get("planning_buffer_ratio", 0.2))

    intervals = free_intervals(day, tz, prefs, busy, now)
    free = int(sum((e - s).total_seconds() for s, e in intervals) // 60)
    capacity = int(free * (1 - ratio))

    blocked, schedulable = [], []
    for r in requests:
        if r.blocked_by:
            blocked.append({"task_id": r.task_id, "title": r.title, "waiting_on": r.blocked_by})
        elif r.minutes <= 0:
            notes.append(f"{r.task_id} has no time requested; skipped")
        else:
            schedulable.append(r)
    schedulable.sort(key=lambda r: sort_key(r, day))
    requested = sum(r.minutes for r in schedulable)

    blocks: list[PlannedBlock] = []
    unscheduled: list[dict] = []
    remaining_capacity = capacity
    slots = [list(iv) for iv in intervals]

    for req in schedulable:
        want = min(req.minutes, remaining_capacity)
        need = want
        # Prefer one contiguous block: the earliest free slot that holds all of it.
        # Only split across slots when no single slot is long enough.
        whole = next((sl for sl in slots if (sl[1] - sl[0]).total_seconds() // 60 >= need), None)
        for slot in ([whole] if whole else slots):
            if need <= 0:
                break
            s, e = slot
            avail = int((e - s).total_seconds() // 60)
            if avail <= 0:
                continue
            chunk = min(need, avail)
            chunk -= chunk % 5 if chunk > 5 else 0
            if chunk < min_block and need >= min_block:
                continue  # too small a gap for meaningful work
            if chunk <= 0:
                continue
            start = s
            end = start + timedelta(minutes=chunk)
            blocks.append(PlannedBlock(req.task_id, req.title, start, end, req.target))
            slot[0] = end + brk
            need -= chunk
        scheduled = want - need
        remaining_capacity -= scheduled
        if scheduled < req.minutes:
            unscheduled.append({
                "task_id": req.task_id, "title": req.title, "requested_minutes": req.minutes,
                "scheduled_minutes": scheduled, "unscheduled_minutes": req.minutes - scheduled,
                "reason": "exceeds realistic capacity after meetings and buffer"
                if remaining_capacity <= 0 else "no free slot long enough",
            })

    if requested > capacity:
        notes.append(
            f"Requested {requested} min of work but realistic capacity is {capacity} min "
            f"({free} min free minus {int(ratio * 100)}% interruption buffer).")
    blocks.sort(key=lambda b: b.start)
    return PlanResult(day, blocks, [b for b in busy], unscheduled, blocked, free, capacity, requested, notes)


def overlaps(a: Interval, b: Interval) -> bool:
    return a[0] < b[1] and b[0] < a[1]

