"""Profile, preferences, plan/features/usage, data export and account deletion (spec sections 12, 19)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..auth.deps import current_user
from ..auth.tokens import revoke_all
from ..config import get_settings
from ..database.session import get_db
from ..models import (AnalyticsEvent, AuditEvent, CalendarEvent, ChatMessage, DailyLog, Document, Meeting, Project,
                      Reminder, Subscription, Task, TimeBlock, User)
from ..security.crypto import verify_password
from ..services import entitlements, preferences, usage
from ..services.audit import audit, jsonable, track
from ..services.plans import features, limits, plan_config
from .auth import user_public
from .errors import ApiError

router = APIRouter(tags=["account"])


class ProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(None, max_length=120)
    timezone: str | None = None
    morning_time: str | None = None
    evening_time: str | None = None
    planning_preferences: dict[str, str] | None = None
    notification_preferences: dict[str, str] | None = None


class DeleteIn(BaseModel):
    password: str
    confirm: bool = Field(..., description="Must be true")


def me_payload(db: Session, u: User) -> dict:
    return user_public(u) | {"preferences": preferences.all_prefs(u),
                             "subscription": entitlements.current(db, u).as_dict()}


@router.get("/me")
def get_me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return me_payload(db, user)


@router.patch("/me")
def patch_me(body: ProfilePatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        if body.display_name is not None:
            user.display_name = body.display_name
        for key in ("timezone", "morning_time", "evening_time"):
            if getattr(body, key) is not None:
                preferences.update(db, user, key, getattr(body, key))
        for group in (body.planning_preferences, body.notification_preferences):
            for k, v in (group or {}).items():
                preferences.update(db, user, k, v)
    except preferences.PreferenceError as e:
        db.rollback()
        raise ApiError(422, "invalid_preference", str(e))
    db.commit()
    return me_payload(db, user)


@router.post("/notifications/preferences")
def notification_prefs(body: dict[str, str], user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        for k, v in body.items():
            if k not in preferences.NOTIFICATION_DEFAULTS and k not in ("morning_time", "evening_time"):
                raise preferences.PreferenceError(f"'{k}' is not a notification preference")
            preferences.update(db, user, k, v)
    except preferences.PreferenceError as e:
        db.rollback()
        raise ApiError(422, "invalid_preference", str(e))
    db.commit()
    return preferences.all_prefs(user)


@router.get("/features")
def get_features(user: User = Depends(current_user), db: Session = Depends(get_db)):
    e = entitlements.current(db, user)
    return {"entitlement": e.entitlement, "tier": e.tier, "features": features(e.tier), "limits": limits(e.tier)}


@router.get("/usage")
def get_usage(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return usage.usage_summary(db, user)


@router.get("/plans")
def get_plans(user: User = Depends(current_user)):
    cfg = plan_config()
    paywall = dict(cfg["paywall"])
    base = (get_settings().public_base_url or "").rstrip("/")
    if base:  # the policy and terms pages are served by this backend (app/api/public.py)
        paywall |= {"terms_url": f"{base}/terms", "privacy_url": f"{base}/privacy"}
    return {"products": cfg["products"], "paywall": paywall,
            "free": {"features": features("free"), "limits": limits("free")},
            "pro": {"features": features("pro"), "limits": limits("pro")},
            "note": "Prices, billing periods and offers are shown from Google Play product details."}


@router.post("/analytics/{name}", status_code=204)
def client_event(name: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Client-side product events (e.g. paywall_viewed, onboarding_completed). No properties accepted."""
    if name not in ("paywall_viewed", "onboarding_completed"):
        raise ApiError(422, "unknown_event", "Unknown event.")
    track(db, user.id, name)
    db.commit()
    return Response(status_code=204)


@router.get("/me/export")
def export_data(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Everything we store about the user, in machine-readable form (privacy: access/portability)."""
    def rows(model, *exclude):
        return [{c.name: jsonable(getattr(r, c.name)) for c in model.__table__.columns if c.name not in exclude}
                for r in db.scalars(select(model).where(model.user_id == user.id))]
    return {"user": user_public(user), "preferences": preferences.all_prefs(user),
            "projects": rows(Project), "tasks": rows(Task), "daily_logs": rows(DailyLog), "time_blocks": rows(TimeBlock),
            "meetings": rows(Meeting), "calendar_events": rows(CalendarEvent), "documents": rows(Document),
            "reminders": rows(Reminder), "chat_messages": rows(ChatMessage, "tool_calls"),
            "subscriptions": rows(Subscription, "purchase_token_encrypted"), "audit_events": rows(AuditEvent)}


def delete_user(db: Session, user: User, reason: str) -> bool:
    """Delete the account and everything linked to it. Returns True if a Play subscription was still renewing."""
    e = entitlements.current(db, user)
    active_sub = e.entitlement == "ENTITLEMENT_PRO" and e.auto_renewing
    revoke_all(db, user.id)
    db.execute(delete(AnalyticsEvent).where(AnalyticsEvent.user_id == user.id))
    db.delete(user)  # ON DELETE CASCADE removes tasks, logs, chats, subscriptions, audit rows, ...
    db.flush()
    audit(db, None, "account_deleted", "User", None, None, None, reason, actor="system")
    db.add(AnalyticsEvent(user_id=None, name="account_deleted", properties={}))
    db.commit()
    return active_sub


@router.delete("/me")
def delete_account(body: DeleteIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Permanently deletes the account and all associated data (cascade). Google Play subscriptions are
    managed by Google; the response tells the user how to cancel so they are not charged again."""
    if not body.confirm or not verify_password(body.password, user.password_hash):
        raise ApiError(403, "confirmation_failed", "Password incorrect or deletion not confirmed.")
    uid = user.id
    active_sub = delete_user(db, user, "user request")
    return {"status": "deleted", "user_id": str(uid),
            "subscription_notice": ("Your Google Play subscription is still active. Cancel it in Google Play > "
                                    "Payments & subscriptions to stop future charges.") if active_sub else None,
            "manage_url": f"https://play.google.com/store/account/subscriptions?package={get_settings().play_package_name}"}
