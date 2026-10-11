"""Entitlement engine (spec sections 9, 20, 21, 30).

Google Play is the billing authority; this module is the authorization authority. Entitlement is
derived from verified subscription rows on every request - there is no 'paid' flag.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..config import get_settings
from ..models import Subscription, User
from . import clock
from .plans import ENTITLEMENT_FREE, ENTITLEMENT_PRO, features, limits, tier_for

ENTITLED_STATUSES = {"ACTIVE", "GRACE_PERIOD"}


def entitlement_of(sub: Subscription, now: datetime | None = None) -> str:
    now = now or clock.utcnow()
    grace = timedelta(hours=get_settings().entitlement_stale_grace_hours)
    if sub.status in ENTITLED_STATUSES:
        if sub.expiry_at is None or sub.expiry_at > now:
            return ENTITLEMENT_PRO
        # Expiry passed but no renewal seen yet (RTDN delayed / Play unreachable): bounded stale grace.
        if now - sub.expiry_at <= grace:
            return ENTITLEMENT_PRO
        return ENTITLEMENT_FREE
    if sub.status == "CANCELED" and sub.expiry_at and sub.expiry_at > now:
        return ENTITLEMENT_PRO  # cancelled: keep access until the paid period ends
    return ENTITLEMENT_FREE


@dataclass
class Entitlement:
    entitlement: str
    tier: str
    status: str | None
    expires_at: datetime | None
    auto_renewing: bool
    product_id: str | None
    base_plan_id: str | None
    needs_attention: str | None  # e.g. payment issue

    def as_dict(self) -> dict:
        return {"entitlement": self.entitlement, "tier": self.tier, "status": self.status,
                "expires_at": self.expires_at.isoformat() if self.expires_at else None,
                "auto_renewing": self.auto_renewing, "product_id": self.product_id,
                "base_plan_id": self.base_plan_id, "needs_attention": self.needs_attention}


def current(db: Session, user: User) -> Entitlement:
    subs = db.scalars(select(Subscription).where(Subscription.user_id == user.id)
                      .order_by(Subscription.expiry_at.desc().nulls_last())).all()
    now = clock.utcnow()
    best = next((s for s in subs if entitlement_of(s, now) == ENTITLEMENT_PRO), None)
    if best:
        attention = "payment_issue" if best.status == "GRACE_PERIOD" else None
        return Entitlement(ENTITLEMENT_PRO, "pro", best.status, best.expiry_at, best.auto_renewing,
                           best.product_id, best.base_plan_id, attention)
    latest = next((s for s in subs if s.status not in ("REPLACED",)), None)
    attention = "payment_issue" if latest and latest.status == "ON_HOLD" else None
    return Entitlement(ENTITLEMENT_FREE, "free", latest.status if latest else None,
                       latest.expiry_at if latest else None, False,
                       latest.product_id if latest else None, latest.base_plan_id if latest else None, attention)


def tier_of(db: Session, user: User) -> str:
    return tier_for(current(db, user).entitlement)


def has_feature(db: Session, user: User, feature: str) -> bool:
    return bool(features(tier_of(db, user)).get(feature, False))


def require_feature(db: Session, user: User, feature: str) -> None:
    if not has_feature(db, user, feature):
        raise ApiError(403, "pro_required", "This is a Pro feature.", feature=feature)


def limit(db: Session, user: User, name: str) -> int:
    return int(limits(tier_of(db, user))[name])
