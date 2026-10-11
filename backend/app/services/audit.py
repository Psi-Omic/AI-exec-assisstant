"""Audit trail and privacy-conscious analytics."""
from __future__ import annotations

import contextvars
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from ..models import AnalyticsEvent, AuditEvent

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

# Analytics events allowed by spec section 24; anything else is rejected so content can't leak in.
ANALYTICS_EVENTS = {
    "account_created", "onboarding_completed", "task_created", "task_completed", "morning_plan_started",
    "morning_plan_completed", "evening_review_completed", "paywall_viewed", "subscription_started",
    "subscription_renewed", "subscription_canceled", "subscription_expired", "meeting_brief_generated",
    "ai_usage_limit_reached", "account_deleted",
}
_ALLOWED_PROP_TYPES = (bool, int, float)


def jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def audit(db: Session, user_id, action: str, entity_type: str, entity_id: Any = None, before: dict | None = None,
          after: dict | None = None, reason: str | None = None, actor: str = "user") -> None:
    db.add(AuditEvent(user_id=user_id, actor=actor, action=action, entity_type=entity_type,
                      entity_id=str(entity_id) if entity_id is not None else None,
                      before=jsonable(before) if before is not None else None,
                      after=jsonable(after) if after is not None else None,
                      reason=(reason or None) and reason[:300], request_id=request_id_var.get()))


def track(db: Session, user_id, name: str, **props: Any) -> None:
    if name not in ANALYTICS_EVENTS:
        raise ValueError(f"unknown analytics event {name}")
    clean = {k: v for k, v in props.items() if isinstance(v, _ALLOWED_PROP_TYPES) or
             (isinstance(v, str) and len(v) <= 40)}  # short enums/ids only, never user content
    db.add(AnalyticsEvent(user_id=user_id, name=name, properties=clean))


def snapshot(obj, fields: list[str]) -> dict:
    return {f: jsonable(getattr(obj, f)) for f in fields}


def diff(before: dict, after: dict) -> tuple[dict, dict]:
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after[k] for k in keys}
