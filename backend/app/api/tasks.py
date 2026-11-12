"""Projects, tasks, subtasks, today, planning and daily review (deterministic; no AI)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from datetime import date as DateT
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.deps import current_user
from ..database.session import get_db
from ..models import DailyLog, Project, Task, User
from ..planning.service import PlanningService
from ..security.idempotency import idempotent
from ..services import entitlements
from ..services.audit import jsonable
from ..tasks.service import DuplicateTask, TaskService, ToolError
from .errors import ApiError

router = APIRouter(tags=["tasks"])

StatusT = Literal["Not Started", "Planned", "In Progress", "Blocked", "Completed", "Cancelled", "Deferred"]
PriorityT = Literal["Critical", "High", "Medium", "Low"]


def rules(fn):
    """Map business-rule errors to 422."""
    try:
        return fn()
    except ToolError as e:
        raise ApiError(422, "rejected", str(e))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectIn(Strict):
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    priority: PriorityT = "Medium"
    deadline: date | None = None


class ProjectPatch(Strict):
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    status: Literal["Active", "On Hold", "Completed", "Cancelled"] | None = None
    priority: PriorityT | None = None
    deadline: date | None = None


class TaskIn(Strict):
    title: str = Field(..., min_length=1, max_length=300)
    project_id: str | None = None
    description: str | None = None
    priority: PriorityT = "Medium"
    deadline: date | None = None
    target: str | None = None
    estimate_minutes: int | None = Field(None, ge=0, le=100000)
    next_action: str | None = None
    notes: str | None = None
    subtasks: list[str] | None = Field(None, max_length=50)
    force: bool = False


class TaskPatch(Strict):
    title: str | None = Field(None, min_length=1, max_length=300)
    project_id: str | None = None
    description: str | None = None
    priority: PriorityT | None = None
    status: StatusT | None = None
    deadline: date | None = None
    planned_date: date | None = None
    target: str | None = None
    estimate_minutes: int | None = Field(None, ge=0)
    actual_minutes: int | None = Field(None, ge=0)
    percent_complete: int | None = Field(None, ge=0, le=100)
    next_action: str | None = None
    blocker: str | None = None
    notes: str | None = None


class SubtaskIn(Strict):
    title: str = Field(..., min_length=1, max_length=300)
    estimate_minutes: int | None = Field(None, ge=0)
    order_index: int | None = None


class SubtaskPatch(Strict):
    title: str | None = Field(None, min_length=1, max_length=300)
    status: StatusT | None = None
    order_index: int | None = None
    estimate_minutes: int | None = Field(None, ge=0)


class Selection(Strict):
    task: str
    minutes: int | None = Field(None, gt=0, le=960)
    target: str | None = None


class PlanIn(Strict):
    date: DateT | None = None
    selections: list[Selection] = Field(..., min_length=1)


class BlockIn(BaseModel):
    model_config = ConfigDict(extra="ignore")  # clients send back the proposal blocks as returned
    task_id: str
    start: datetime
    end: datetime
    minutes: int = Field(..., gt=0)
    target: str | None = None


class ConfirmIn(Strict):
    date: DateT
    blocks: list[BlockIn]


class ReviewEntry(Strict):
    task: str
    outcome: Literal["completed", "partial", "not_started", "blocked", "cancelled"]
    percent_complete: int | None = Field(None, ge=0, le=100)
    effort_minutes: int | None = Field(None, ge=0)
    actual_result: str | None = None
    blocker: str | None = None
    next_action: str | None = None
    notes: str | None = None


class ReviewIn(Strict):
    date: DateT | None = None
    entries: list[ReviewEntry] = Field(..., min_length=1)


class RescheduleIn(Strict):
    tasks: list[str] = Field(..., min_length=1)
    new_date: date
    from_date: date | None = None


# ----------------------------------------------------------------- projects
def project_dict(ts: TaskService, p: Project) -> dict:
    return {"id": str(p.id), "ref": ts.ref(p), "name": p.name, "description": p.description, "status": p.status,
            "priority": p.priority, "deadline": jsonable(p.deadline)}


@router.get("/projects")
def list_projects(include_closed: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    q = select(Project).where(Project.user_id == user.id).order_by(Project.seq)
    if not include_closed:
        q = q.where(Project.status.in_(["Active", "On Hold"]))
    return [project_dict(ts, p) for p in db.scalars(q)]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                   idempotency_key: str | None = Header(None)):
    ts = TaskService(db, user)

    def work():
        p, created = rules(lambda: ts.create_project(body.name, body.description, body.priority, body.deadline))
        return (201 if created else 200), project_dict(ts, p)
    return idempotent(db, user, idempotency_key, body.model_dump(), work)


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: ProjectPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    p = rules(lambda: ts.update_project(ts.project(project_id), body.model_dump(exclude_unset=True)))
    db.commit()
    return project_dict(ts, p)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    ts.delete_project(ts.project(project_id))
    db.commit()
    return Response(status_code=204)


# -------------------------------------------------------------------- tasks
@router.get("/tasks")
def list_tasks(q: str | None = None, status: list[StatusT] | None = Query(None), project_id: str | None = None,
               priority: PriorityT | None = None, due_before: date | None = None, overdue_only: bool = False,
               include_closed: bool = False, limit: int = Query(100, ge=1, le=500),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    rows = rules(lambda: ts.search_tasks(q, status, project_id, priority, due_before, overdue_only, include_closed, limit))
    return [ts.task_dict(t) for t in rows]


@router.post("/tasks", status_code=201)
def create_task(body: TaskIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                idempotency_key: str | None = Header(None)):
    ts = TaskService(db, user)

    def work():
        try:
            t = rules(lambda: ts.create_task(body.title, body.project_id, None, body.description, body.priority,
                                             body.deadline, body.target, body.estimate_minutes, None, body.notes,
                                             None, body.next_action, body.subtasks, body.force))
        except DuplicateTask as d:
            raise ApiError(409, "possible_duplicate", "A very similar open task already exists.",
                           existing=[ts.task_dict(x) for x in d.existing])
        return 201, ts.task_dict(t, detail=True)
    return idempotent(db, user, idempotency_key, body.model_dump(), work)


@router.get("/tasks/{task_id}")
def get_task(task_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    return ts.task_dict(ts.task(task_id), detail=True)


@router.patch("/tasks/{task_id}")
def patch_task(task_id: str, body: TaskPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    changes = body.model_dump(exclude_unset=True)
    if "project_id" in changes:
        changes["project"] = changes.pop("project_id")
    res = rules(lambda: ts.update_task(ts.task(task_id), changes, reason="edited in app"))
    db.commit()
    return ts.task_dict(ts.task(task_id), detail=True) | {"warnings": res.get("warnings", [])}


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    ts.delete_task(ts.task(task_id))
    db.commit()
    return Response(status_code=204)


@router.post("/tasks/{task_id}/subtasks", status_code=201)
def add_subtask(task_id: str, body: SubtaskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    s, _ = ts.create_subtask(ts.task(task_id), body.title, body.estimate_minutes, body.order_index)
    db.commit()
    return ts.subtask_dict(s)


@router.patch("/subtasks/{subtask_id}")
def patch_subtask(subtask_id: str, body: SubtaskPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    s = rules(lambda: ts.update_subtask(ts.subtask(subtask_id), body.model_dump(exclude_unset=True)))
    db.commit()
    return ts.subtask_dict(s)


@router.delete("/subtasks/{subtask_id}", status_code=204)
def delete_subtask(subtask_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ts = TaskService(db, user)
    ts.delete_subtask(ts.subtask(subtask_id))
    db.commit()
    return Response(status_code=204)


# -------------------------------------------------------- today / planning
@router.get("/today")
def today(date_: date | None = Query(None, alias="date"), user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..google import sheets
    sheets.refresh(str(user.id))  # edits made in the Google Sheet show up in the app
    return PlanningService(db, user).get_today(date_)


@router.post("/today/plan")
def propose_plan(body: PlanIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    entitlements.require_feature(db, user, "basic_planning")
    return rules(lambda: PlanningService(db, user).propose(body.date, [s.model_dump(exclude_none=True) for s in body.selections]))


@router.post("/today/plan/confirm")
def confirm_plan(body: ConfirmIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                 idempotency_key: str | None = Header(None)):
    entitlements.require_feature(db, user, "basic_planning")
    ps = PlanningService(db, user)
    if len({b.task_id for b in body.blocks}) > entitlements.limit(db, user, "plan_tasks_per_day"):
        raise ApiError(403, "limit_reached", "Too many tasks for your plan.")
    plan = {"date": body.date.isoformat(), "blocks": [b.model_dump(mode="json") for b in body.blocks]}
    return idempotent(db, user, idempotency_key, plan, lambda: (200, rules(lambda: ps.apply_plan(plan))))


@router.post("/daily-review")
def daily_review(body: ReviewIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                 idempotency_key: str | None = Header(None)):
    ps = PlanningService(db, user)
    return idempotent(db, user, idempotency_key, body.model_dump(mode="json"),
                      lambda: (200, rules(lambda: ps.record_review(body.date, [e.model_dump(exclude_none=True) for e in body.entries]))))


@router.post("/daily-review/reschedule")
def reschedule(body: RescheduleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    res = rules(lambda: PlanningService(db, user).apply_reschedule(body.tasks, body.new_date, body.from_date))
    db.commit()
    return res


@router.get("/reviews/weekly")
def weekly_review(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Pro: deterministic weekly productivity summary from the daily log."""
    entitlements.require_feature(db, user, "weekly_review")
    ps = PlanningService(db, user)
    end = ps.today()
    start = end - timedelta(days=6)
    logs = db.scalars(select(DailyLog).where(DailyLog.user_id == user.id, DailyLog.date >= start, DailyLog.date <= end)).all()
    completed = {r.task_id for r in logs if r.status == "Completed"}
    blockers = [r.blocker for r in logs if r.blocker]
    effort = sum(r.effort_minutes or 0 for r in logs)
    planned = {r.task_id for r in logs if r.planned_target}
    ts = TaskService(db, user)
    return {"from": start.isoformat(), "to": end.isoformat(), "tasks_completed": len(completed),
            "tasks_planned": len(planned), "plan_completion_rate": round(len(completed & planned) / len(planned), 2) if planned else None,
            "effort_minutes_logged": effort, "blockers": blockers[:10],
            "completed": [ts.task_dict(t) for t in (db.get(Task, i) for i in completed) if t],
            "still_open_overdue": [ts.task_dict(t) for t in ts.search_tasks(overdue_only=True)]}

