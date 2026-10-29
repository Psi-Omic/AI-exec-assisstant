"""AI usage metering and quotas (spec section 15). Periods reset at the user's local midnight / month start."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..models import AIRequest, UsageCounter, User
from . import clock, entitlements
from .audit import track
from .plans import limits, price_micro_usd


def _periods(user: User) -> list[tuple[str, date]]:
    today = clock.now_in(user.timezone).date()
    return [("day", today), ("month", today.replace(day=1))]


def _counter(db: Session, user: User, feature: str, period: str, start: date) -> UsageCounter:
    db.execute(insert(UsageCounter).values(user_id=user.id, feature=feature, period=period, period_start=start)
               .on_conflict_do_nothing(index_elements=["user_id", "feature", "period", "period_start"]))
    return db.scalar(select(UsageCounter).where(UsageCounter.user_id == user.id, UsageCounter.feature == feature,
                                                UsageCounter.period == period, UsageCounter.period_start == start)
                     .with_for_update())


def reserve_ai_message(db: Session, user: User) -> None:
    """Count one AI interaction against daily and monthly quotas, or raise 429 ai_limit_reached."""
    from ..config import get_settings
    cap = get_settings().ai_global_daily_calls
    if cap > 0:
        since = clock.utcnow() - timedelta(hours=24)
        used = db.scalar(select(func.count()).select_from(AIRequest).where(AIRequest.created_at >= since)) or 0
        if used >= cap:
            raise ApiError(503, "ai_busy", "The assistant is at capacity right now. Please try again later.")
    tier = entitlements.tier_of(db, user)
    lim = limits(tier)
    caps = {"day": lim["ai_messages_per_day"], "month": lim["ai_messages_per_month"]}
    counters = [(p, _counter(db, user, "ai_message", p, s)) for p, s in _periods(user)]
    for period, c in counters:
        if c.count >= caps[period]:
            track(db, user.id, "ai_usage_limit_reached", period=period, tier=tier)
            db.commit()
            raise ApiError(429, "ai_limit_reached",
                           f"You've used all {caps[period]} AI messages for this {period}."
                           + (" Upgrade to Pro for more." if tier == "free" else ""),
                           period=period, limit=caps[period], tier=tier)
    for _, c in counters:
        c.count += 1


def refund_ai_message(db: Session, user: User) -> None:
    for p, s in _periods(user):
        c = _counter(db, user, "ai_message", p, s)
        c.count = max(0, c.count - 1)


def record_llm_call(db: Session, user: User, feature: str, model: str, tokens_in: int, tokens_out: int,
                    latency_ms: int, status: str) -> None:
    cost = price_micro_usd(model, tokens_in, tokens_out)
    db.add(AIRequest(user_id=user.id, feature=feature, model=model, tokens_in=tokens_in, tokens_out=tokens_out,
                     cost_micro_usd=cost, latency_ms=latency_ms, status=status))
    for p, s in _periods(user):
        c = _counter(db, user, "ai_tokens", p, s)
        c.tokens_in += tokens_in
        c.tokens_out += tokens_out
        c.cost_micro_usd += cost


def usage_summary(db: Session, user: User) -> dict:
    tier = entitlements.tier_of(db, user)
    lim = limits(tier)
    out = {"tier": tier, "ai_messages": {}}
    for p, s in _periods(user):
        c = db.scalar(select(UsageCounter).where(UsageCounter.user_id == user.id, UsageCounter.feature == "ai_message",
                                                 UsageCounter.period == p, UsageCounter.period_start == s))
        cap = lim["ai_messages_per_day" if p == "day" else "ai_messages_per_month"]
        used = c.count if c else 0
        out["ai_messages"][p] = {"used": used, "limit": cap, "remaining": max(0, cap - used),
                                 "period_start": s.isoformat()}
    from ..models import Project, Task  # local import to avoid cycles
    from sqlalchemy import func
    active_tasks = db.scalar(select(func.count()).select_from(Task).where(
        Task.user_id == user.id, Task.status.notin_(["Completed", "Cancelled"])))
    active_projects = db.scalar(select(func.count()).select_from(Project).where(
        Project.user_id == user.id, Project.status.in_(["Active", "On Hold"])))
    out["active_tasks"] = {"used": active_tasks, "limit": lim["active_tasks"]}
    out["active_projects"] = {"used": active_projects, "limit": lim["active_projects"]}
    return out
