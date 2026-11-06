"""Deterministic tools the model may request (spec section 13).

The model only *requests* operations. Each request is validated here (Pydantic schema, unknown
fields rejected), authorized (every lookup is scoped to the signed-in user), checked against plan
entitlements and business rules, and executed in a SAVEPOINT so a failed tool leaves no partial writes.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..documents.service import DocumentService
from ..meetings.service import MeetingService
from ..models import ConversationState, Reminder, User
from ..planning.service import PlanningService
from ..planning.workflows import Workflows
from ..services import clock, entitlements, preferences, usage
from ..services.audit import audit, jsonable, track
from ..tasks.service import DuplicateTask, TaskService, ToolError

StatusT = Literal["Not Started", "Planned", "In Progress", "Blocked", "Completed", "Cancelled", "Deferred"]
PriorityT = Literal["Critical", "High", "Medium", "Low"]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(None, description="Short reason recorded in the audit log")


class CreateProject(Args):
    name: str
    description: str | None = None
    priority: PriorityT = "Medium"
    deadline: date | None = None


class ProjectChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    description: str | None = None
    status: Literal["Active", "On Hold", "Completed", "Cancelled"] | None = None
    priority: PriorityT | None = None
    deadline: date | None = None


class UpdateProject(Args):
    project: str = Field(..., description="Project ref like P-3")
    changes: ProjectChanges


class Empty(Args):
    pass


class CreateTask(Args):
    title: str = Field(..., description="Short imperative title")
    project: str | None = Field(None, description="Project ref like P-3")
    project_name: str | None = Field(None, description="Existing project name the user mentioned")
    description: str | None = None
    priority: PriorityT = "Medium"
    deadline: date | None = Field(None, description="Hard deadline, only if the user gave one")
    target: str | None = Field(None, description="Measurable target / definition of done")
    estimate_minutes: int | None = Field(None, ge=0, le=100000)
    dependencies: list[str] | None = Field(None, description="Task refs this task waits on")
    subtasks: list[str] | None = Field(None, description="Optional subtask titles, in order")
    next_action: str | None = None
    notes: str | None = None
    force: bool = Field(False, description="Create even if a similar open task exists (user confirmed)")


class TaskChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    description: str | None = None
    priority: PriorityT | None = None
    status: StatusT | None = None
    deadline: date | None = None
    target: str | None = None
    planned_date: date | None = None
    percent_complete: int | None = Field(None, ge=0, le=100)
    estimate_minutes: int | None = Field(None, ge=0)
    dependencies: list[str] | None = None
    project: str | None = None
    next_action: str | None = None
    blocker: str | None = None
    notes: str | None = Field(None, description="Replaces notes; prefer append_notes")


class UpdateTask(Args):
    task: str = Field(..., description="Task ref like T-12")
    changes: TaskChanges = Field(default_factory=TaskChanges)
    append_notes: str | None = None
    confirm_deadline_change: bool = Field(False, description="True only after the user explicitly confirmed")
    confirm_overwrite: bool = Field(False, description="True only after the user confirmed replacing text")


class TaskRef(Args):
    task: str


class SearchTasks(Args):
    query: str | None = None
    status: list[StatusT] | None = None
    project: str | None = None
    priority: PriorityT | None = None
    due_before: date | None = None
    overdue_only: bool = False
    include_closed: bool = False
    limit: int = Field(25, ge=1, le=100)


class CreateSubtask(Args):
    task: str
    title: str
    estimate_minutes: int | None = Field(None, ge=0)


class UpdateSubtask(Args):
    subtask_id: str
    status: StatusT | None = None
    title: str | None = None


class LogDailyUpdate(Args):
    task: str
    day: date | None = None
    planned_target: str | None = None
    actual_result: str | None = None
    effort_minutes: int | None = Field(None, ge=0)
    status: StatusT | None = None
    blocker: str | None = None
    next_action: str | None = None
    notes: str | None = None


class DayArg(Args):
    day: date | None = None


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str
    minutes: int | None = Field(None, gt=0, le=960)
    target: str | None = None


class ProposeDailyPlan(Args):
    day: date | None = None
    selections: list[Selection]


class CreateTimeBlock(Args):
    task: str
    start: datetime
    end: datetime


class Range(Args):
    start: datetime
    end: datetime


class Hours(Args):
    hours: int = Field(24, ge=1, le=336)


class MeetingRef(Args):
    meeting: str = Field(..., description="Meeting ref like M-4")


class AddMeetingNotes(Args):
    meeting: str
    notes: str | None = Field(None, description="Use 'Decision: ...' and 'Action: ...' lines")
    project: str | None = None
    follow_up_status: Literal["Pending", "In Progress", "Done", "Not Needed"] | None = None


class SearchDocuments(Args):
    query: str | None = None
    project: str | None = None
    tags: list[str] | None = None


class RegisterDocument(Args):
    title: str
    path_or_url: str
    source: str | None = None
    project: str | None = None
    tags: list[str] | None = None


class CreateReminder(Args):
    when: datetime = Field(..., description="ISO datetime in the user's timezone")
    message: str
    task: str | None = None


class CancelReminder(Args):
    reminder_id: str


class UpdatePreference(Args):
    key: Literal[tuple(preferences.TYPES)]  # type: ignore[valid-type]
    value: str


class ReviewEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str
    outcome: Literal["completed", "partial", "not_started", "blocked", "cancelled"]
    percent_complete: int | None = Field(None, ge=0, le=100)
    effort_minutes: int | None = Field(None, ge=0)
    actual_result: str | None = None
    blocker: str | None = None
    next_action: str | None = None
    notes: str | None = None


class RecordReview(Args):
    day: date | None = None
    entries: list[ReviewEntry]


class ApplyReschedule(Args):
    tasks: list[str]
    new_date: date
    from_date: date | None = None


@dataclass
class ToolContext:
    db: Session
    user: User

    @property
    def tasks(self) -> TaskService:
        return TaskService(self.db, self.user, "assistant")

    @property
    def planning(self) -> PlanningService:
        return PlanningService(self.db, self.user, "assistant")

    @property
    def meetings(self) -> MeetingService:
        return MeetingService(self.db, self.user, "assistant")

    def state(self) -> ConversationState:
        return Workflows(self.db, self.user).state()


@dataclass
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    handler: Callable[[ToolContext, Any], Any]
    feature: str | None = None  # entitlement feature required


def _dump(m: BaseModel) -> dict:
    return m.model_dump(exclude_none=True)


# ------------------------------------------------------------------ handlers
def h_create_task(c: ToolContext, a: CreateTask):
    ts = c.tasks
    try:
        t = ts.create_task(**{k: v for k, v in _dump(a).items()})
    except DuplicateTask as d:
        return {"status": "possible_duplicate", "message": "An open task with a very similar title exists. Update it "
                "instead, or call create_task again with force=true if the user confirms it is new.",
                "existing": [ts.task_dict(x) for x in d.existing]}
    return {"status": "created", "task": ts.task_dict(t, detail=True)}


def h_update_task(c: ToolContext, a: UpdateTask):
    ts = c.tasks
    return ts.update_task(ts.task(a.task), _dump(a.changes), a.reason, a.confirm_deadline_change, a.confirm_overwrite,
                          a.append_notes)


def h_search(c: ToolContext, a: SearchTasks):
    ts = c.tasks
    return [ts.task_dict(t) for t in ts.search_tasks(a.query, a.status, a.project, a.priority, a.due_before,
                                                      a.overdue_only, a.include_closed, a.limit)]


def h_create_subtask(c: ToolContext, a: CreateSubtask):
    ts = c.tasks
    s, created = ts.create_subtask(ts.task(a.task), a.title, a.estimate_minutes, reason=a.reason)
    return {"status": "created" if created else "exists", "subtask": ts.subtask_dict(s)}


def h_update_subtask(c: ToolContext, a: UpdateSubtask):
    ts = c.tasks
    changes = {k: v for k, v in {"status": a.status, "title": a.title}.items() if v is not None}
    return ts.subtask_dict(ts.update_subtask(ts.subtask(a.subtask_id), changes, a.reason))


def h_log(c: ToolContext, a: LogDailyUpdate):
    ts = c.tasks
    d = _dump(a)
    t = ts.task(d.pop("task"))
    return ts.log_dict(ts.log_daily_update(t, **d))


def h_propose(c: ToolContext, a: ProposeDailyPlan):
    plan = c.planning.propose(a.day, [s.model_dump(exclude_none=True) for s in a.selections])
    st = c.state()
    Workflows(c.db, c.user).set(st, st.mode if st.mode != "idle" else "planning", "plan_proposed",
                                date.fromisoformat(plan["date"]), {**st.payload, "proposed_plan": plan})
    return plan | {"next_step": "Present the plan with times. If over capacity explain and ask what should move. "
                                "Only call confirm_daily_plan after the user agrees."}


def h_confirm(c: ToolContext, a: Empty):
    st = c.state()
    plan = (st.payload or {}).get("proposed_plan")
    if not plan:
        raise ToolError("No proposed plan to confirm. Call propose_daily_plan first.")
    res = c.planning.apply_plan(plan, a.reason or "user confirmed daily plan")
    payload = {k: v for k, v in st.payload.items() if k != "proposed_plan"} | {"confirmed_plan": plan}
    Workflows(c.db, c.user).set(st, st.mode, "plan_confirmed", st.day, payload)
    if st.mode == "morning":
        track(c.db, c.user.id, "morning_plan_completed")
    return res


def h_calendar(c: ToolContext, a: Range):
    ps = c.planning
    days = entitlements.limit(c.db, c.user, "calendar_days_ahead")
    s, e = ps.as_dt(a.start), ps.as_dt(a.end)
    cap = ps.day_bounds(ps.today())[0] + timedelta(days=days)
    note = None
    if e > cap:
        e, note = cap, f"Your plan shows the calendar {days} day(s) ahead."
    return {"events": [x.as_dict() for x in ps.calendar.get_events(s, e)], "timezone": c.user.timezone,
            "last_synced": jsonable(ps.calendar.last_synced()), "note": note}


def h_upcoming(c: ToolContext, a: Hours):
    ms = c.meetings
    now = clock.utcnow()
    ms.sync(now - timedelta(hours=1), now + timedelta(hours=a.hours))
    return [ms.as_dict(m) for m in ms.upcoming(a.hours)]


def h_review(c: ToolContext, a: RecordReview):
    res = c.planning.record_review(a.day, [e.model_dump(exclude_none=True) for e in a.entries])
    st = c.state()
    Workflows(c.db, c.user).set(st, st.mode, "reschedule_proposed", a.day or c.planning.today(),
                                {**st.payload, "reschedule": res["reschedule_proposal"]})
    return res | {"next_step": "Summarise what was recorded. Offer the reschedule proposal; apply only if the user agrees."}


def h_apply_reschedule(c: ToolContext, a: ApplyReschedule):
    res = c.planning.apply_reschedule(a.tasks, a.new_date, a.from_date, a.reason or "user approved reschedule")
    st = c.state()
    if st.mode == "evening" or st.phase == "reschedule_proposed":
        Workflows(c.db, c.user).set(st, "idle", None, None, {})
    return res


def h_reminder(c: ToolContext, a: CreateReminder):
    ps = c.planning
    due = ps.as_dt(a.when)
    if due <= clock.utcnow():
        raise ToolError("Reminder time must be in the future")
    active = len(c.db.scalars(select(Reminder).where(Reminder.user_id == c.user.id, Reminder.status == "pending")).all())
    cap = entitlements.limit(c.db, c.user, "active_reminders")
    if active >= cap:
        raise ApiError(403, "limit_reached", f"Your plan allows {cap} active reminders.")
    t = c.tasks.task(a.task) if a.task else None
    r = Reminder(user_id=c.user.id, due_at=due, message=a.message[:500], task_id=t.id if t else None)
    c.db.add(r)
    c.db.flush()
    audit(c.db, c.user.id, "create", "Reminder", r.id, None, {"due": due, "message": a.message}, a.reason, actor="assistant")
    return {"status": "created", "reminder_id": str(r.id), "due": due.isoformat()}


def h_list_reminders(c: ToolContext, a: Empty):
    return [{"reminder_id": str(r.id), "due": r.due_at.isoformat(), "message": r.message}
            for r in c.db.scalars(select(Reminder).where(Reminder.user_id == c.user.id, Reminder.status == "pending")
                                  .order_by(Reminder.due_at))]


def h_cancel_reminder(c: ToolContext, a: CancelReminder):
    import uuid as _uuid
    try:
        r = c.db.get(Reminder, _uuid.UUID(a.reminder_id))
    except ValueError:
        r = None
    if r is None or r.user_id != c.user.id:
        raise ToolError(f"No reminder {a.reminder_id}")
    r.status = "cancelled"
    audit(c.db, c.user.id, "cancel", "Reminder", r.id, None, None, a.reason, actor="assistant")
    return {"status": "cancelled"}


def h_docs_search(c: ToolContext, a: SearchDocuments):
    ds = DocumentService(c.db, c.user, "assistant")
    pid = c.tasks.project(a.project).id if a.project else None
    return [ds.as_dict(d) for d in ds.search(a.query, pid, a.tags)]


def h_docs_register(c: ToolContext, a: RegisterDocument):
    ds = DocumentService(c.db, c.user, "assistant")
    d, created = ds.register(a.title, a.path_or_url, a.source, a.project, a.tags, a.reason)
    return {"status": "created" if created else "exists", "document": ds.as_dict(d)}


def h_update_project(c: ToolContext, a: UpdateProject):
    ts = c.tasks
    p = ts.update_project(ts.project(a.project), _dump(a.changes), a.reason)
    return {"ref": ts.ref(p), "name": p.name, "status": p.status, "priority": p.priority, "deadline": jsonable(p.deadline)}


def h_create_project(c: ToolContext, a: CreateProject):
    ts = c.tasks
    p, created = ts.create_project(a.name, a.description, a.priority, a.deadline, a.reason)
    return {"status": "created" if created else "exists", "project": {"ref": ts.ref(p), "name": p.name}}


def h_list_projects(c: ToolContext, a: Empty):
    from ..models import Project
    ts = c.tasks
    return [{"ref": ts.ref(p), "name": p.name, "status": p.status, "priority": p.priority, "deadline": jsonable(p.deadline)}
            for p in c.db.scalars(select(Project).where(Project.user_id == c.user.id).order_by(Project.seq))]


def h_meeting_notes(c: ToolContext, a: AddMeetingNotes):
    ms = c.meetings
    return ms.as_dict(ms.add_notes(ms.meeting(a.meeting), a.notes, a.project, a.follow_up_status, a.reason))


def h_pref(c: ToolContext, a: UpdatePreference):
    try:
        return preferences.update(c.db, c.user, a.key, a.value, a.reason or "user request", actor="assistant")
    except preferences.PreferenceError as e:
        raise ToolError(str(e)) from None


TOOLS: list[Tool] = [
    Tool("create_project", "Create a project.", CreateProject, h_create_project),
    Tool("update_project", "Update a project by ref.", UpdateProject, h_update_project),
    Tool("list_projects", "List projects.", Empty, h_list_projects),
    Tool("create_task", "Create a task (optionally with subtasks). Search first if the user may mean an existing task. "
         "Returns possible_duplicate instead of creating when a similar open task exists.", CreateTask, h_create_task),
    Tool("update_task", "Update a task by ref. Deadline changes and overwriting existing description/notes/target return "
         "needs_confirmation unless the matching confirm flag is set after explicit user approval.", UpdateTask, h_update_task),
    Tool("get_task", "Get a task with subtasks.", TaskRef, lambda c, a: c.tasks.task_dict(c.tasks.task(a.task), detail=True)),
    Tool("search_tasks", "Search tasks. Open tasks only unless include_closed or status is set.", SearchTasks, h_search),
    Tool("create_subtask", "Add a subtask to a task.", CreateSubtask, h_create_subtask),
    Tool("update_subtask", "Update a subtask by id.", UpdateSubtask, h_update_subtask),
    Tool("log_daily_update", "Record progress for a task on a day (upsert; safe to repeat).", LogDailyUpdate, h_log),
    Tool("get_today_plan", "Snapshot for a day: calendar, overdue / due-soon / high-priority / blocked tasks, blocks, log.",
         DayArg, lambda c, a: c.planning.get_today(a.day)),
    Tool("propose_daily_plan", "Run the deterministic scheduler for selected tasks around calendar commitments. Saves "
         "nothing; stores a proposal awaiting the user's confirmation.", ProposeDailyPlan, h_propose, "basic_planning"),
    Tool("confirm_daily_plan", "Persist the last proposed plan after the user explicitly agrees.", Empty, h_confirm,
         "basic_planning"),
    Tool("create_time_block", "Create one work block for a task; refuses overlaps with meetings/blocks.", CreateTimeBlock,
         lambda c, a: c.planning.create_time_block(a.task, a.start, a.end, a.reason)),
    Tool("get_calendar_events", "Read calendar events in a time range.", Range, h_calendar),
    Tool("list_upcoming_meetings", "List meetings in the next N hours.", Hours, h_upcoming),
    Tool("get_meeting_context", "Prepare a grounded meeting brief from stored tasks, projects, notes and documents.",
         MeetingRef, lambda c, a: c.meetings.generate_brief(a.meeting), "meeting_brief"),
    Tool("add_meeting_notes", "Append notes (Decision:/Action: lines) to a meeting or link it to a project.",
         AddMeetingNotes, h_meeting_notes),
    Tool("search_documents", "Search registered documents.", SearchDocuments, h_docs_search, "documents"),
    Tool("register_document", "Register a document link for a project.", RegisterDocument, h_docs_register, "documents"),
    Tool("create_reminder", "Schedule a one-off reminder.", CreateReminder, h_reminder),
    Tool("list_reminders", "List pending reminders.", Empty, h_list_reminders),
    Tool("cancel_reminder", "Cancel a reminder.", CancelReminder, h_cancel_reminder),
    Tool("get_preferences", "Read planning and notification preferences.", Empty,
         lambda c, a: preferences.all_prefs(c.user)),
    Tool("update_preference", "Change a preference (e.g. morning_time=07:30, quiet_start=22:30, work_end=17:30, "
         "workdays=Mon,Tue,Wed,Thu,Fri, meeting_reminder_minutes=15).", UpdatePreference, h_pref),
    Tool("record_evening_review", "Record the evening review for several tasks at once and get a reschedule proposal.",
         RecordReview, h_review),
    Tool("propose_reschedule", "Suggest moving unfinished work to the next workday (no writes).", DayArg,
         lambda c, a: c.planning.propose_reschedule(a.day)),
    Tool("apply_reschedule", "Move tasks' planned date after the user agrees. Never changes deadlines.", ApplyReschedule,
         h_apply_reschedule),
    Tool("get_subscription_status", "The user's plan (Free/Pro) and renewal status.", Empty,
         lambda c, a: entitlements.current(c.db, c.user).as_dict()),
    Tool("get_usage", "The user's AI usage and plan limits.", Empty, lambda c, a: usage.usage_summary(c.db, c.user)),
]
BY_NAME = {t.name: t for t in TOOLS}


def _inline(schema: dict) -> dict:
    defs = schema.pop("$defs", {})

    def walk(n, in_properties=False):
        if isinstance(n, dict):
            if "$ref" in n and not in_properties:
                return walk(copy.deepcopy(defs[n["$ref"].split("/")[-1]]))
            # "title" is schema decoration, except inside "properties", where it can be a field's name (create_task)
            return {k: walk(v, k == "properties" and not in_properties) for k, v in n.items()
                    if in_properties or k != "title"}
        if isinstance(n, list):
            return [walk(v) for v in n]
        return n
    return walk(schema)


_FORMAT_HINT = {"date": "YYYY-MM-DD", "time": "HH:MM", "date-time": "ISO 8601 date and time"}
_DROP = {"additionalProperties", "default", "exclusiveMinimum", "exclusiveMaximum", "title", "format"}


def _portable(n):
    """Reduce a Pydantic JSON schema to the subset every provider accepts (OpenAI, Gemini's OpenAI-compatible
    endpoint, Anthropic, Groq): optional fields become plain types (`anyOf [X, null]` -> X, since they're simply not
    in `required`), and keywords some providers reject are dropped. Dates keep a hint in the description. Tool
    arguments are still validated strictly by the Pydantic models in execute()."""
    if isinstance(n, list):
        return [_portable(v) for v in n]
    if not isinstance(n, dict):
        return n
    if "anyOf" in n:
        options = [o for o in n["anyOf"] if o.get("type") != "null"]
        if len(options) == 1:
            merged = {**{k: v for k, v in n.items() if k != "anyOf"}, **options[0]}
            if "description" in n and "description" in options[0]:
                merged["description"] = n["description"]
            return _portable(merged)
    out = {}
    for k, v in n.items():
        if k in _DROP:
            continue
        out[k] = v if k in ("properties", "enum", "required") and not isinstance(v, dict) else _portable(v)
    if k_fmt := n.get("format"):
        hint = _FORMAT_HINT.get(k_fmt)
        if hint:
            out["description"] = (out.get("description", "") + f" ({hint})").strip()
    if "properties" in out:
        out["properties"] = {name: _portable(s) for name, s in n["properties"].items()}
    return out


def openai_schemas() -> list[dict]:
    return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": _portable(_inline(t.args.model_json_schema()))}}
            for t in TOOLS]


def execute(ctx: ToolContext, name: str, raw: str | dict | None) -> dict:
    tool = BY_NAME.get(name)
    if tool is None:
        return {"ok": False, "error": "unknown_tool", "message": f"Unknown tool {name}"}
    try:
        data = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
        args = tool.args.model_validate(data)
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid_json", "message": "arguments were not valid JSON"}
    except ValidationError as exc:
        return {"ok": False, "error": "invalid_arguments",
                "details": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}
    if tool.feature and not entitlements.has_feature(ctx.db, ctx.user, tool.feature):
        return {"ok": False, "error": "pro_required", "message": f"'{name}' is a Pro feature. Tell the user briefly; "
                "do not pressure them."}
    sp = ctx.db.begin_nested()
    try:
        result = tool.handler(ctx, args)
        sp.commit()
        return {"ok": True, "result": jsonable(result)}
    except (ToolError, ValueError) as exc:
        sp.rollback()
        return {"ok": False, "error": "rejected", "message": str(exc)}
    except ApiError as exc:
        sp.rollback()
        return {"ok": False, "error": exc.detail.get("code"), "message": exc.detail.get("message")}
