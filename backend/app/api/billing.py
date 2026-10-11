"""Subscription status, purchase verification, restore/sync and Play RTDN webhook."""
from __future__ import annotations

import logging
import secrets

from fastapi import APIRouter, Body, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth.deps import current_user
from ..billing.service import BillingService
from ..config import get_settings
from ..database.session import get_db
from ..models import User
from ..security.ratelimit import limiter
from .errors import ApiError

router = APIRouter(tags=["subscription"])
log = logging.getLogger("app.billing")


class VerifyIn(BaseModel):
    purchase_token: str = Field(..., min_length=10, max_length=4096)
    product_id: str = Field(..., max_length=100)


class SyncIn(BaseModel):
    purchases: list[VerifyIn] = Field(default_factory=list, max_length=20)


@router.get("/subscription")
def subscription(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return BillingService(db).status(user)


@router.post("/subscription/google/verify")
def verify(body: VerifyIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    limiter.check(f"verify:{user.id}", 20)
    return BillingService(db).verify(user, body.purchase_token, body.product_id)


@router.post("/subscription/sync")
def sync(body: SyncIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Restore purchases / second device: the app sends the tokens from queryPurchasesAsync()."""
    limiter.check(f"sync:{user.id}", 20)
    return BillingService(db).sync_user(user, [p.model_dump() for p in body.purchases])


def _verify_pubsub(authorization: str | None, token: str | None) -> None:
    s = get_settings()
    if s.rtdn_audience:
        from google.auth.transport import requests as grequests
        from google.oauth2 import id_token
        if not authorization or not authorization.lower().startswith("bearer "):
            raise ApiError(401, "unauthenticated", "missing push token")
        try:
            claims = id_token.verify_oauth2_token(authorization.split(" ", 1)[1], grequests.Request(), audience=s.rtdn_audience)
        except ValueError:
            raise ApiError(401, "unauthenticated", "invalid push token")
        if s.rtdn_service_account_email and (claims.get("email") != s.rtdn_service_account_email
                                             or not claims.get("email_verified")):
            raise ApiError(403, "forbidden", "unexpected push identity")
        return
    if s.rtdn_shared_token:
        if not token or not secrets.compare_digest(token, s.rtdn_shared_token):
            raise ApiError(401, "unauthenticated", "invalid token")
        return
    if s.is_hosted:
        raise ApiError(503, "not_configured", "RTDN authentication not configured")


@router.post("/billing/google/rtdn")
def rtdn(envelope: dict = Body(...), authorization: str | None = Header(None), token: str | None = Query(None),
         db: Session = Depends(get_db)):
    """Pub/Sub push endpoint for Google Play Real-time Developer Notifications.
    2xx acknowledges the message; 5xx makes Pub/Sub redeliver (used when Play is temporarily unavailable)."""
    _verify_pubsub(authorization, token)
    result = BillingService(db).handle_rtdn(envelope)
    log.info("rtdn handled: %s", result.get("status"))
    return result
