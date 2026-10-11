"""Deterministic project / task / subtask / daily-log operations for ONE authenticated user.

Every query is scoped to `self.user.id`, so a client-supplied ID for another user's record
behaves exactly like a missing record (404). Business rules (spec section 14) are enforced here, not in
prompts: duplicate detection, no silent overwrite of user text, confirmation for deadline changes made
by the assistant, lifecycle consistency, plan limits, and audit of every write.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..api.errors import ApiError, not_found
from ..models import DailyLog, Project, Subtask, Task, User
from ..services import clock, entitlements
from ..services.audit import audit, diff, jsonable, snapshot, track

STATUSES = ["Not Started", "Planned", "In Progress", "Blocked", "Completed", "Cancelled", "Deferred"]
OPEN = {"Not Started", "Planned", "In Progress", "Blocked", "Deferred"}
CLOSED = {"Completed", "Cancelled"}
PRIORITIES = ["Critical", "High", "Medium", "Low"]
PRIORITY_RANK = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
PROJECT_STATUSES = ["Active", "On Hold", "Completed", "Cancelled"]
STOPWORDS = {"the", "a", "an", "to", "for", "of", "and", "on", "in", "my", "by", "with", "finish", "complete", "do",
             "work", "task"}
PROTECTED_TEXT = ("description", "notes", "target")
TASK_FIELDS = ["title", "description", "status", "priority", "deadline", "planned_date", "planned_start",
               "planned_end", "estimate_minutes", "actual_minutes", "percent_complete", "dependencies", "next_action",
               "blocker", "target", "notes", "project_id"]


class ToolError(Exception):
    """Business-rule error returned to the LLM (and mapped to 4xx for REST)."""


class DuplicateTask(Exception):
    def __init__(self, existing: list[Task]):
        super().__init__("possible duplicate")
        self.existing = existing


def norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower())).strip()


def tokens(text: str | None) -> set[str]:
    return {t for t in norm(text).split() if t not in STOPWORDS and len(t) > 1}


def check_choice(value: str, allowed: list[str], what: str) -> str:
    for a in allowed:
        if a.lower() == str(value).strip().lower():
            return a
    raise ToolError(f"Invalid {what} '{value}'. Use one of {allowed}")


REF_RE = re.compile(r"^\s*([TPM])-(\d+)\s*$", re.I)


class TaskService:
    def __init__(self, db: Session, user: User, actor: str = "user"):
        self.db = db
        self.user = user
        self.actor = actor

    # ----------------------------------------------------------------- helpers
    def today(self) -> date:
        return clock.now_in(self.user.timezone).date()

    def next_seq(self, model) -> int:
        """Per-user, per-type short reference (T-1, P-1, M-1). The user row lock serializes allocation."""
        self.db.scalar(select(User.id).where(User.id == self.user.id).with_for_update())
        return (self.db.scalar(select(func.max(model.seq)).where(model.user_id == self.user.id)) or 0) + 1

    def audit(self, action: str, entity_type: str, entity_id, before=None, after=None, reason=None):
        audit(self.db, self.user.id, action, entity_type, entity_id, before, after, reason, actor=self.actor)

    @staticmethod
    def ref(obj) -> str:
        prefix = {"Task": "T", "Project": "P", "Meeting": "M"}[type(obj).__name__]
        return f"{prefix}-{obj.seq}"

    def _get_scoped(self, model, ref_or_id: str | uuid.UUID, prefix: str):
        if isinstance(ref_or_id, uuid.UUID):
            obj = self.db.get(model, ref_or_id)
            return obj if obj is not None and obj.user_id == self.user.id else None
        s = str(ref_or_id).strip()
        m = REF_RE.match(s)
        if m and m.group(1).upper() == prefix and hasattr(model, "seq"):
            return self.db.scalar(select(model).where(model.user_id == self.user.id, model.seq == int(m.group(2))))
        try:
            uid = uuid.UUID(s)
        except ValueError:
            return None
        obj = self.db.get(model, uid)
        return obj if obj is not None and obj.user_id == self.user.id else None

    def task(self, ref) -> Task:
        t = self._get_scoped(Task, ref, "T")
        if t is None:
            raise ToolError(f"No task {ref}") if self.actor == "assistant" else not_found("task")
        return t

    def project(self, ref) -> Project:
        p = self._get_scoped(Project, ref, "P")
        if p is None:
            raise ToolError(f"No project {ref}") if self.actor == "assistant" else not_found("project")
        return p

    def subtask(self, sid) -> Subtask:
        try:
            s = self.db.get(Subtask, uuid.UUID(str(sid)))
        except ValueError:
            s = None
        if s is None or s.user_id != self.user.id:
            raise ToolError(f"No subtask {sid}") if self.actor == "assistant" else not_found("subtask")
        return s

    # --------------------------------------------------------------- projects
    def resolve_project(self, project: str | None = None, project_name: str | None = None) -> Project | None:
        if project:
            return self.project(project)
        if not project_name:
            return None
        projects = self.db.scalars(select(Project).where(Project.user_id == self.user.id)).all()
        exact = [p for p in projects if norm(p.name) == norm(project_name)]
        if len(exact) == 1:
            return exact[0]
        wt = tokens(project_name) - {"project"}
        partial = [p for p in projects if wt and wt <= tokens(p.name)]
        if len(partial) == 1:
            return partial[0]
        if partial:
            raise ToolError(f"Ambiguous project '{project_name}'; candidates: {[(self.ref(p), p.name) for p in partial]}")
        raise ToolError(f"No project matches '{project_name}'. Existing: {[(self.ref(p), p.name) for p in projects]}. "
                        "Ask the user whether to create it or file the task without a project.")

    def create_project(self, name: str, description: str | None = None, priority: str = "Medium",
                       deadline: date | None = None, reason: str | None = None) -> tuple[Project, bool]:
        name = (name or "").strip()
        if not name:
            raise ToolError("Project name is required")
        existing = self.db.scalar(select(Project).where(Project.user_id == self.user.id,
                                                        func.lower(Project.name) == name.lower()))
        if existing:
            return existing, False
        active = self.db.scalar(select(func.count()).select_from(Project).where(
            Project.user_id == self.user.id, Project.status.in_(["Active", "On Hold"])))
        cap = entitlements.limit(self.db, self.user, "active_projects")
        if active >= cap:
            raise ApiError(403, "limit_reached", f"Your plan allows {cap} active projects.", limit="active_projects", cap=cap)
        p = Project(user_id=self.user.id, seq=self.next_seq(Project), name=name[:200], description=description,
                    priority=check_choice(priority, PRIORITIES, "priority"), deadline=deadline)
        self.db.add(p)
        self.db.flush()
        self.audit("create", "Project", p.id, None, snapshot(p, ["name", "priority", "deadline"]), reason)
        return p, True

    def update_project(self, p: Project, changes: dict, reason: str | None = None) -> Project:
        allowed = {"name", "description", "status", "priority", "deadline"}
        bad = set(changes) - allowed
        if bad:
            raise ToolError(f"Cannot change {sorted(bad)} on a project")
        before = snapshot(p, list(allowed))
        if "status" in changes:
            changes["status"] = check_choice(changes["status"], PROJECT_STATUSES, "project status")
        if "priority" in changes:
            changes["priority"] = check_choice(changes["priority"], PRIORITIES, "priority")
        for k, v in changes.items():
            setattr(p, k, v)
        self.db.flush()
        b, a = diff(before, snapshot(p, list(allowed)))
        if a:
            self.audit("update", "Project", p.id, b, a, reason)
        return p

    def delete_project(self, p: Project, reason: str | None = None) -> None:
        self.audit("delete", "Project", p.id, snapshot(p, ["name", "status"]), None, reason)
        self.db.delete(p)

    # ------------------------------------------------------------------ tasks
    def find_similar_open(self, title: str) -> list[Task]:
        def dup_tokens(t):
            return {w for w in norm(t).split() if w not in STOPWORDS}
        want, wt = norm(title), dup_tokens(title)
        out = []
        for t in self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status.in_(OPEN))):
            have, tt = norm(t.title), dup_tokens(t.title)
            jacc = len(wt & tt) / len(wt | tt) if wt | tt else 0
            if want == have or (wt and wt == tt) or (SequenceMatcher(None, want, have).ratio() >= 0.9 and jacc >= 0.6):
                out.append(t)
        return out

    def _dependencies(self, refs: list[str] | None) -> list[str]:
        return [str(self.task(r).id) for r in (refs or [])]

    def open_dependencies(self, t: Task) -> list[Task]:
        out = []
        for dep in t.dependencies or []:
            d = self.db.get(Task, uuid.UUID(dep))
            if d is not None and d.user_id == self.user.id and d.status not in CLOSED:
                out.append(d)
        return out

    def create_task(self, title: str, project: str | None = None, project_name: str | None = None,
                    description: str | None = None, priority: str = "Medium", deadline: date | None = None,
                    target: str | None = None, estimate_minutes: int | None = None,
                    dependencies: list[str] | None = None, notes: str | None = None, status: str | None = None,
                    next_action: str | None = None, subtasks: list[str] | None = None, force: bool = False,
                    reason: str | None = None) -> Task:
        title = (title or "").strip()
        if not title:
            raise ToolError("Task title is required")
        proj = self.resolve_project(project, project_name)
        if not force:
            similar = self.find_similar_open(title)
            if similar:
                raise DuplicateTask(similar)
        active = self.db.scalar(select(func.count()).select_from(Task).where(
            Task.user_id == self.user.id, Task.status.in_(OPEN)))
        cap = entitlements.limit(self.db, self.user, "active_tasks")
        if active >= cap:
            raise ApiError(403, "limit_reached", f"Your plan allows {cap} active tasks.", limit="active_tasks", cap=cap)
        if estimate_minutes is not None and estimate_minutes < 0:
            raise ToolError("estimate cannot be negative")
        t = Task(user_id=self.user.id, seq=self.next_seq(Task), title=title[:300], description=description,
                 project_id=proj.id if proj else None, priority=check_choice(priority, PRIORITIES, "priority"),
                 status=check_choice(status or "Not Started", STATUSES, "status"), deadline=deadline, target=target,
                 estimate_minutes=estimate_minutes, dependencies=self._dependencies(dependencies), notes=notes,
                 next_action=next_action)
        self.db.add(t)
        self.db.flush()
        for i, st in enumerate(subtasks or []):
            if st and st.strip():
                self.db.add(Subtask(user_id=self.user.id, task_id=t.id, title=st.strip()[:300], order_index=i))
        self.db.flush()
        self.audit("create", "Task", t.id, None, snapshot(t, ["title", "priority", "deadline", "estimate_minutes"])
                   | {"ref": self.ref(t), "subtasks": len(subtasks or [])}, reason)
        track(self.db, self.user.id, "task_created", via=self.actor)
        return t

    def update_task(self, t: Task, changes: dict[str, Any], reason: str | None = None,
                    confirm_deadline_change: bool = False, confirm_overwrite: bool = False,
                    append_notes: str | None = None) -> dict:
        allowed = {"title", "description", "priority", "status", "deadline", "target", "planned_date",
                   "percent_complete", "estimate_minutes", "actual_minutes", "dependencies", "notes", "project",
                   "next_action", "blocker"}
        bad = set(changes) - allowed
        if bad:
            raise ToolError(f"Cannot change {sorted(bad)}")
        c = dict(changes)
        if "project" in c:
            c["project_id"] = self.project(c.pop("project")).id if c["project"] else None
        if "status" in c:
            c["status"] = check_choice(c["status"], STATUSES, "status")
        if "priority" in c:
            c["priority"] = check_choice(c["priority"], PRIORITIES, "priority")
        if "percent_complete" in c and c["percent_complete"] is not None and not 0 <= int(c["percent_complete"]) <= 100:
            raise ToolError("percent_complete must be 0-100")
        if "dependencies" in c:
            c["dependencies"] = self._dependencies(c["dependencies"])

        # Confirmation rules apply to assistant-initiated edits; a user editing a field directly IS the confirmation.
        if self.actor == "assistant":
            needs = []
            if "deadline" in c and t.deadline and c["deadline"] != t.deadline and not confirm_deadline_change:
                needs.append(f"deadline change {t.deadline} -> {c['deadline']}")
            for f in PROTECTED_TEXT:
                if f in c and getattr(t, f) and c[f] != getattr(t, f) and not confirm_overwrite:
                    needs.append(f"overwrite of existing '{f}' (current: {getattr(t, f)!r})"
                                 + ("; use append_notes to add instead" if f == "notes" else ""))
            if needs:
                return {"status": "needs_confirmation", "task": self.ref(t), "requires": needs,
                        "message": "Ask the user to confirm, then retry with the matching confirm_* flag."}
        if append_notes:
            base = c.get("notes", t.notes) or ""
            c["notes"] = (base + f"\n[{self.today()}] {append_notes.strip()}").strip()
        pc = c.get("percent_complete")
        if c.get("status") == "Completed":
            c.setdefault("percent_complete", 100)
        elif pc == 100 and "status" not in c:
            c["status"] = "Completed"
        elif pc and pc > 0 and "status" not in c and t.status in ("Not Started", "Planned"):
            c["status"] = "In Progress"
        before = snapshot(t, TASK_FIELDS)
        was_open = t.status in OPEN
        for k, v in c.items():
            setattr(t, k, v)
        self.db.flush()
        b, a = diff(before, snapshot(t, TASK_FIELDS))
        if a:
            self.audit("update", "Task", t.id, b, a, reason)
        if was_open and t.status == "Completed":
            track(self.db, self.user.id, "task_completed", via=self.actor)
        warnings = []
        if t.status in OPEN and t.deadline and t.planned_date and t.planned_date > t.deadline:
            warnings.append("Planned date is after the hard deadline.")
        return {"status": "updated" if a else "unchanged", "task": self.task_dict(t), "changed": a, "warnings": warnings}

    def delete_task(self, t: Task, reason: str | None = None) -> None:
        self.audit("delete", "Task", t.id, snapshot(t, ["title", "status"]) | {"ref": self.ref(t)}, None, reason)
        self.db.delete(t)

    def search_tasks(self, query: str | None = None, status: list[str] | None = None, project: str | None = None,
                     priority: str | None = None, due_before: date | None = None, overdue_only: bool = False,
                     include_closed: bool = False, limit: int = 50) -> list[Task]:
        q = select(Task).where(Task.user_id == self.user.id)
        if status:
            q = q.where(Task.status.in_([check_choice(s, STATUSES, "status") for s in status]))
        elif not include_closed:
            q = q.where(Task.status.in_(OPEN))
        if project:
            q = q.where(Task.project_id == self.project(project).id)
        if priority:
            q = q.where(Task.priority == check_choice(priority, PRIORITIES, "priority"))
        if due_before:
            q = q.where(Task.deadline <= due_before)
        if overdue_only:
            q = q.where(Task.deadline < self.today())
        rows = self.db.scalars(q).all()
        if query:
            m = REF_RE.match(query)
            if m and m.group(1).upper() == "T":
                return [t for t in rows if t.seq == int(m.group(2))]
            qt = tokens(query)
            scored = []
            for t in rows:
                text = tokens(" ".join(filter(None, [t.title, t.description, t.notes])))
                overlap = len(qt & text)
                score = overlap + SequenceMatcher(None, norm(query), norm(t.title)).ratio()
                if overlap or score >= 0.6:
                    scored.append((score, t))
            scored.sort(key=lambda x: -x[0])
            rows = [t for _, t in scored]
        else:
            rows = sorted(rows, key=lambda t: (t.deadline or date.max, PRIORITY_RANK.get(t.priority, 2), t.seq))
        return rows[:limit]

    def task_dict(self, t: Task, detail: bool = False) -> dict:
        p = self.db.get(Project, t.project_id) if t.project_id else None
        d = {"id": str(t.id), "ref": self.ref(t), "title": t.title, "status": t.status, "priority": t.priority,
             "deadline": jsonable(t.deadline), "planned_date": jsonable(t.planned_date),
             "planned_start": jsonable(t.planned_start), "planned_end": jsonable(t.planned_end),
             "percent_complete": t.percent_complete, "estimate_minutes": t.estimate_minutes,
             "actual_minutes": t.actual_minutes, "project": ({"id": str(p.id), "ref": self.ref(p), "name": p.name} if p else None),
             "next_action": t.next_action, "blocker": t.blocker, "target": t.target,
             "subtask_progress": f"{sum(1 for s in t.subtasks if s.status == 'Completed')}/{len(t.subtasks)}"}
        if detail:
            d |= {"description": t.description, "notes": t.notes,
                  "dependencies": [self.ref(x) for x in (self.db.get(Task, uuid.UUID(i)) for i in t.dependencies) if x],
                  "open_dependencies": [self.ref(x) for x in self.open_dependencies(t)],
                  "subtasks": [self.subtask_dict(s) for s in t.subtasks],
                  "created_at": jsonable(t.created_at), "updated_at": jsonable(t.updated_at)}
        return d

    # -------------------------------------------------------------- subtasks
    def create_subtask(self, t: Task, title: str, estimate_minutes: int | None = None, order_index: int | None = None,
                       reason: str | None = None) -> tuple[Subtask, bool]:
        for s in t.subtasks:
            if norm(s.title) == norm(title):
                return s, False
        s = Subtask(user_id=self.user.id, task_id=t.id, title=title.strip()[:300], estimate_minutes=estimate_minutes,
                    order_index=order_index if order_index is not None else len(t.subtasks))
        self.db.add(s)
        self.db.flush()
        self.db.refresh(t)
        self.audit("create", "Subtask", s.id, None, {"task": self.ref(t), "title": s.title}, reason)
        return s, True

    def update_subtask(self, s: Subtask, changes: dict, reason: str | None = None) -> Subtask:
        allowed = {"title", "status", "order_index", "estimate_minutes"}
        bad = set(changes) - allowed
        if bad:
            raise ToolError(f"Cannot change {sorted(bad)} on a subtask")
        before = snapshot(s, list(allowed))
        if "status" in changes:
            changes["status"] = check_choice(changes["status"], STATUSES, "status")
            s.completed_at = clock.utcnow() if changes["status"] == "Completed" else None
        for k, v in changes.items():
            setattr(s, k, v)
        self.db.flush()
        b, a = diff(before, snapshot(s, list(allowed)))
        if a:
            self.audit("update", "Subtask", s.id, b, a, reason)
        return s

    def delete_subtask(self, s: Subtask, reason: str | None = None) -> None:
        self.audit("delete", "Subtask", s.id, {"title": s.title}, None, reason)
        self.db.delete(s)

    @staticmethod
    def subtask_dict(s: Subtask) -> dict:
        return {"id": str(s.id), "task_id": str(s.task_id), "title": s.title, "status": s.status,
                "order_index": s.order_index, "estimate_minutes": s.estimate_minutes,
                "completed_at": jsonable(s.completed_at)}

    # ------------------------------------------------------------- daily log
    def log_daily_update(self, t: Task, day: date | None = None, planned_target: str | None = None,
                         actual_result: str | None = None, effort_minutes: int | None = None,
                         status: str | None = None, blocker: str | None = None, next_action: str | None = None,
                         notes: str | None = None, reason: str | None = None) -> DailyLog:
        """Upsert keyed on (user, date, task): repeated updates never create duplicate rows."""
        d = day or self.today()
        fields = {"planned_target": planned_target, "actual_result": actual_result, "effort_minutes": effort_minutes,
                  "status": check_choice(status, STATUSES, "status") if status else None, "blocker": blocker,
                  "next_action": next_action}
        fields = {k: v for k, v in fields.items() if v is not None}
        row = self.db.scalar(select(DailyLog).where(DailyLog.user_id == self.user.id, DailyLog.task_id == t.id,
                                                    DailyLog.date == d).with_for_update())
        if row:
            before = snapshot(row, list(fields) + ["notes"])
            for k, v in fields.items():
                setattr(row, k, v)
            if notes:
                row.notes = ((row.notes or "") + "\n" + notes).strip()
            self.db.flush()
            b, a = diff(before, snapshot(row, list(fields) + ["notes"]))
            if a:
                self.audit("update", "DailyLog", row.id, b, a, reason)
            return row
        row = DailyLog(user_id=self.user.id, task_id=t.id, date=d, notes=notes, **fields)
        self.db.add(row)
        self.db.flush()
        self.audit("create", "DailyLog", row.id, None, {"task": self.ref(t), "date": d} | fields, reason)
        return row

    @staticmethod
    def log_dict(r: DailyLog) -> dict:
        return {"id": str(r.id), "date": r.date.isoformat(), "task_id": str(r.task_id), "planned_target": r.planned_target,
                "actual_result": r.actual_result, "effort_minutes": r.effort_minutes, "status": r.status,
                "blocker": r.blocker, "next_action": r.next_action, "notes": r.notes}


def parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ToolError(f"Invalid date '{value}'; use YYYY-MM-DD") from None
