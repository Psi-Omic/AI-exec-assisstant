"""Morning / evening state machines, persisted per user in conversation_state.

  idle
  morning:  awaiting_goals -> plan_proposed -> plan_confirmed
  planning: plan_proposed -> plan_confirmed         (ad-hoc planning)
  evening:  awaiting_review -> reschedule_proposed -> idle

Opening messages are generated deterministically from stored data (no AI cost, no fabrication).
"""
from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from ..models import ChatMessage, ConversationState, User
from ..services import clock
from ..services.audit import track
from .service import PlanningService
from .timeutil import fmt_date

ACTIVE = {"morning", "evening", "planning"}


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


class Workflows:
    def __init__(self, db: Session, user: User):
        self.db, self.user = db, user

    def state(self) -> ConversationState:
        st = self.db.get(ConversationState, self.user.id)
        if st is None:
            st = ConversationState(user_id=self.user.id, mode="idle", payload={})
            self.db.add(st)
            self.db.flush()
        today = clock.now_in(self.user.timezone).date()
        if st.mode in ACTIVE and st.day and st.day < today:
            self.set(st, "idle", None, None, {})
        return st

    def set(self, st: ConversationState, mode: str, phase: str | None, day: date | None, payload: dict | None = None):
        st.mode, st.phase, st.day = mode, phase, day
        st.payload = payload if payload is not None else st.payload
        self.db.flush()

    def say(self, text: str) -> str:
        self.db.add(ChatMessage(user_id=self.user.id, role="assistant", content=text, visible=True))
        return text

    def morning_text(self, d: date) -> str:
        snap = PlanningService(self.db, self.user).get_today(d)
        c = snap["counts"]
        parts = [f"Good morning. You have {plural(c['open'], 'open task')}"
                 + (f" ({c['overdue']} overdue)" if c["overdue"] else "")
                 + f", {plural(c['meetings'], 'meeting')} today and {plural(c['due_this_week'], 'deadline')} in the next 7 days."]
        if snap["calendar"]["last_synced"] is None:
            parts.append("(Your calendar hasn't synced yet, so meetings may be missing.)")
        evs = [e for e in snap["calendar"]["events"] if not e["all_day"]]
        if evs:
            parts.append("Meetings: " + "; ".join(f"{e['start'][11:16]} {e['title']}" for e in evs[:5]))
        urgent = snap["overdue"] + [t for t in snap["due_within_7_days"] if t not in snap["overdue"]]
        if urgent:
            parts.append("Deadlines: " + "; ".join(
                f"{t['title']} ({'overdue, ' if t in snap['overdue'] else ''}due {fmt_date(date.fromisoformat(t['deadline']))}) [{t['ref']}]"
                for t in urgent[:4]))
        if snap["blocked"]:
            parts.append("Blocked: " + "; ".join(f"{t['title']} [{t['ref']}]" for t in snap["blocked"][:3]))
        if snap.get("conflicts"):
            parts.append("Calendar conflicts: " + "; ".join(f"{x['a']} overlaps {x['b']}" for x in snap["conflicts"][:3]))
        parts.append("What would you like to accomplish today?")
        return "\n".join(parts)

    def spoken_briefing(self, d: date) -> str:
        """The wake-up briefing, written to be read aloud: no codes, lists or symbols."""
        snap = PlanningService(self.db, self.user).get_today(d)
        c = snap["counts"]
        first = (self.user.display_name or "").split(" ")[0]
        parts = [f"Good morning{', ' + first if first else ''}."]
        if c["open"]:
            parts.append(f"You have {plural(c['open'], 'open task')}"
                         + (f", and {c['overdue']} of them {'is' if c['overdue'] == 1 else 'are'} overdue" if c["overdue"] else "")
                         + ".")
        else:
            parts.append("You have no open tasks.")
        evs = [e for e in snap["calendar"]["events"] if not e["all_day"]]
        if evs:
            parts.append(f"Today you have {plural(len(evs), 'meeting')}: "
                         + ", ".join(f"{e['title']} at {e['start'][11:16]}" for e in evs[:4]) + ".")
        elif snap["calendar"]["last_synced"] is None:
            parts.append("I can't see your calendar yet. You can connect it in Settings.")
        else:
            parts.append("No meetings today.")
        overdue_ids = {t["id"] for t in snap["overdue"]}
        urgent = snap["overdue"] + [t for t in snap["due_within_7_days"] if t["id"] not in overdue_ids]

        def when(t: dict) -> str:
            due = date.fromisoformat(t["deadline"])
            if t["id"] in overdue_ids:
                return "which is overdue"
            if due == d:
                return "due today"
            return "due tomorrow" if (due - d).days == 1 else f"due {due:%A}"

        leftover = [t for t in PlanningService(self.db, self.user).unfinished_for_day(d - timedelta(days=1))
                    if t.status not in ("Completed", "Cancelled")]
        if leftover:
            parts.append(f"Left over from yesterday: {join([t.title for t in leftover[:3]])}.")
        if urgent:
            parts.append("Most urgent: " + "; ".join(f"{t['title']}, {when(t)}" for t in urgent[:3]) + ".")
        parts.append("What would you like to get done today?")
        return " ".join(parts)

    def spoken_evening(self, d: date) -> str:
        """The evening check-in, written to be read aloud: what got done today, what's still open, what tomorrow holds."""
        from datetime import datetime, time as dtime
        from sqlalchemy import select
        from ..models.entities import Task
        from ..tasks.service import OPEN
        start = datetime.combine(d, dtime.min, tzinfo=ZoneInfo(self.user.timezone))
        done = self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status == "Completed",
                                                  Task.updated_at >= start)).all()
        ps = PlanningService(self.db, self.user)
        left = ps.unfinished_for_day(d)
        tomorrow = d + timedelta(days=1)
        due_tomorrow = self.db.scalars(select(Task).where(Task.user_id == self.user.id, Task.status.in_(OPEN),
                                                          Task.deadline <= tomorrow)).all()
        first = (self.user.display_name or "").split(" ")[0]
        parts = [f"Good evening{', ' + first if first else ''}."]
        if done:
            names = [t.title for t in done[:3]]
            parts.append(f"Today you finished {plural(len(done), 'task')}: {join(names)}"
                         + (" and more" if len(done) > 3 else "") + ". Nice work.")
        else:
            parts.append("I haven't seen any tasks marked done today.")
        if left:
            parts.append(f"Still open from today's plan: {join([t.title for t in left[:3]])}.")
        if due_tomorrow:
            parts.append(f"Due by tomorrow: {join([t.title for t in due_tomorrow[:3]])}.")
        tmr = ps.get_today(tomorrow)
        evs = [e for e in tmr["calendar"]["events"] if not e["all_day"]]
        if evs:
            parts.append(f"Tomorrow starts with {evs[0]['title']} at {evs[0]['start'][11:16]}"
                         + (f", and you have {plural(len(evs), 'meeting')} in total." if len(evs) > 1 else "."))
        parts.append("How did today go? Tell me what you finished, what's stuck, and what should move to tomorrow.")
        return " ".join(parts)

    def start_morning(self, d: date | None = None) -> str:
        d = d or clock.now_in(self.user.timezone).date()
        text = self.morning_text(d)
        self.set(self.state(), "morning", "awaiting_goals", d, {})
        track(self.db, self.user.id, "morning_plan_started")
        return self.say(text)

    def start_evening(self, d: date | None = None) -> str:
        d = d or clock.now_in(self.user.timezone).date()
        ps = PlanningService(self.db, self.user)
        planned = ps.unfinished_for_day(d)
        if planned:
            names = [t.title for t in planned[:4]]
            listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            text = (f"Evening review: how did {listed} go?\nTell me what you completed, what's partly done (roughly what %), "
                    "what you didn't start or dropped, anything that blocked you, and what should move to tomorrow.")
        else:
            text = "Evening review: nothing was formally planned today. What did you get done, what's blocked, and what changed?"
        self.set(self.state(), "evening", "awaiting_review", d, {"review_tasks": [ps.tasks.ref(t) for t in planned]})
        return self.say(text)

    def guidance(self, st: ConversationState) -> str:
        if st.mode == "morning" and st.phase == "awaiting_goals":
            return ("MORNING PLANNING - the user is replying to the morning check-in. Map what they want to do to existing "
                    "task refs (search_tasks; create_task only for genuinely new work). If they did not say how long, use the "
                    "estimate or ask. Include measurable targets. Then call propose_daily_plan and present the blocks with times. "
                    "If over capacity, say so and ask what should move. Ask before changing any deadline or priority.")
        if st.phase == "plan_proposed":
            blocks = "; ".join(f"{b.get('task_ref')} {b['start'][11:16]}-{b['end'][11:16]}"
                               for b in (st.payload.get("proposed_plan") or {}).get("blocks", []))
            return (f"A DAILY PLAN IS AWAITING CONFIRMATION: {blocks or '(no blocks)'}. If the user agrees, call "
                    "confirm_daily_plan. If they want changes, call propose_daily_plan again.")
        if st.phase == "plan_confirmed":
            return "Today's plan is confirmed. Help with updates; re-plan with propose_daily_plan if asked."
        if st.mode == "evening" and st.phase == "awaiting_review":
            return ("EVENING REVIEW - planned tasks under review: " + (", ".join(st.payload.get("review_tasks", [])) or "none")
                    + ". Convert the reply into ONE record_evening_review call (completed / partial with % / not_started / "
                    "blocked / cancelled, effort, blocker, next action). Ask only if something essential is ambiguous. "
                    "Use the user's own words for percentages ('halfway' = 50).")
        if st.phase == "reschedule_proposed":
            return ("RESCHEDULE PROPOSED - offer to move unfinished work to the suggested date; call apply_reschedule only "
                    "after the user agrees. Never change hard deadlines here.")
        return ""
