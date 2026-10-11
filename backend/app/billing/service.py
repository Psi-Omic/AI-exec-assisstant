"""Purchase verification, synchronization and Real-time Developer Notifications (spec sections 10, 20, 21).

Rules:
* Google Play is the billing authority; state always comes from purchases.subscriptionsv2.get.
* A purchase token binds to exactly one account: obfuscatedExternalAccountId must match the user's
  HMAC-derived id, and a token already linked to another user is refused.
* Verification is idempotent (token hash is unique); duplicate requests return the same state.
* Pro is granted only from a verified state; a failed verification never grants anything.
* New purchases are acknowledged server-side (required within 3 days).
"""
from __future__ import annotations

import base64
import json
import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..config import get_settings
from ..models import BillingEvent, Subscription, User
from ..security.crypto import decrypt, encrypt, sha256_hex
from ..services import clock, entitlements
from ..services.audit import audit, track
from ..services.plans import ENTITLEMENT_PRO, accepted_products
from .play import PlayTokenInvalid, PlayUnavailable, get_play_client

log = logging.getLogger("app.billing")

STATE_MAP = {
    "SUBSCRIPTION_STATE_ACTIVE": "ACTIVE",
    "SUBSCRIPTION_STATE_IN_GRACE_PERIOD": "GRACE_PERIOD",
    "SUBSCRIPTION_STATE_ON_HOLD": "ON_HOLD",
    "SUBSCRIPTION_STATE_PAUSED": "PAUSED",
    "SUBSCRIPTION_STATE_CANCELED": "CANCELED",
    "SUBSCRIPTION_STATE_EXPIRED": "EXPIRED",
    "SUBSCRIPTION_STATE_PENDING": "PENDING",
    "SUBSCRIPTION_STATE_PENDING_PURCHASE_CANCELED": "EXPIRED",
}
# RTDN subscriptionNotification.notificationType codes (logged; state is always re-read from the API)
RTDN_TYPES = {1: "RECOVERED", 2: "RENEWED", 3: "CANCELED", 4: "PURCHASED", 5: "ON_HOLD", 6: "IN_GRACE_PERIOD",
              7: "RESTARTED", 8: "PRICE_CHANGE_CONFIRMED", 9: "DEFERRED", 10: "PAUSED", 11: "PAUSE_SCHEDULE_CHANGED",
              12: "REVOKED", 13: "EXPIRED", 17: "ITEMS_CHANGED", 18: "CANCELLATION_SCHEDULED",
              19: "PRICE_CHANGE_UPDATED", 20: "PENDING_PURCHASE_CANCELED", 22: "PRICE_STEP_UP_CONSENT_UPDATED"}


def _ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _account_id(resource: dict) -> str | None:
    ids = resource.get("externalAccountIdentifiers") or {}
    return ids.get("obfuscatedExternalAccountId") or ids.get("obfuscatedAccountId")


class BillingService:
    def __init__(self, db: Session):
        self.db = db
        self.play = get_play_client()

    # --------------------------------------------------------------- apply
    def _apply(self, sub: Subscription, resource: dict) -> Subscription:
        items = resource.get("lineItems") or []
        item = max(items, key=lambda li: li.get("expiryTime") or "", default={})
        sub.provider_state = resource.get("subscriptionState")
        sub.status = STATE_MAP.get(sub.provider_state or "", "PENDING")
        sub.product_id = item.get("productId") or sub.product_id
        sub.base_plan_id = (item.get("offerDetails") or {}).get("basePlanId") or sub.base_plan_id
        sub.offer_id = (item.get("offerDetails") or {}).get("offerId")
        sub.expiry_at = _ts(item.get("expiryTime"))
        sub.auto_renewing = bool((item.get("autoRenewingPlan") or {}).get("autoRenewEnabled"))
        sub.started_at = _ts(resource.get("startTime")) or sub.started_at
        sub.latest_order_id = resource.get("latestOrderId") or item.get("latestSuccessfulOrderId")
        sub.test_purchase = "testPurchase" in resource
        sub.acknowledged = resource.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"
        sub.last_verified_at = clock.utcnow()
        linked = resource.get("linkedPurchaseToken")
        if linked:
            sub.linked_token_reference = sha256_hex(linked)
            old = self.db.scalar(select(Subscription).where(Subscription.purchase_token_reference == sub.linked_token_reference))
            if old is not None and old.id != sub.id and old.user_id == sub.user_id:
                old.status = "REPLACED"  # upgrade / downgrade / resubscribe superseded the old token
                old.entitlement = "ENTITLEMENT_FREE"
        sub.entitlement = entitlements.entitlement_of(sub)
        return sub

    def _acknowledge_if_needed(self, sub: Subscription, token: str) -> None:
        if not sub.acknowledged and sub.status in ("ACTIVE", "GRACE_PERIOD"):
            try:
                self.play.acknowledge(sub.product_id, token)
                sub.acknowledged = True
            except PlayUnavailable:
                log.warning("acknowledge deferred for subscription %s", sub.id)  # retried by the sync job

    def _event(self, source: str, user_id, token_ref: str | None, outcome: str, notification_type: str | None = None,
               message_id: str | None = None) -> bool:
        stmt = insert(BillingEvent).values(user_id=user_id, source=source, token_reference=token_ref, outcome=outcome[:200],
                                           notification_type=notification_type, message_id=message_id)
        if message_id:
            stmt = stmt.on_conflict_do_nothing(index_elements=["message_id"])
        return self.db.execute(stmt.returning(BillingEvent.id)).first() is not None

    # -------------------------------------------------------------- verify
    def verify(self, user: User, token: str, product_id: str) -> dict:
        if not token or len(token) > 4096:
            raise ApiError(422, "invalid_token", "Invalid purchase token.")
        if product_id not in accepted_products():
            raise ApiError(422, "unknown_product", "Unknown subscription product.")
        ref = sha256_hex(token)
        existing = self.db.scalar(select(Subscription).where(Subscription.purchase_token_reference == ref).with_for_update())
        if existing is not None and existing.user_id != user.id:
            self._event("verify", user.id, ref, "rejected: token belongs to another account")
            audit(self.db, user.id, "purchase_rejected", "Subscription", None, None, {"reason": "other_account"},
                  actor="billing")
            self.db.commit()
            raise ApiError(409, "purchase_owned_by_other_account",
                           "This Google Play purchase is linked to a different account. Sign in with that account "
                           "to use it.")
        try:
            resource = self.play.get_subscription(token)
        except PlayTokenInvalid:
            self._event("verify", user.id, ref, "invalid token")
            self.db.commit()
            raise ApiError(400, "purchase_invalid", "Google Play could not verify this purchase.")
        except PlayUnavailable:
            raise ApiError(503, "play_unavailable", "Google Play is temporarily unavailable. Your purchase is safe - "
                           "we'll retry automatically.", retry=True)
        items = resource.get("lineItems") or []
        if not any(li.get("productId") in accepted_products() for li in items):
            raise ApiError(422, "unknown_product", "Unknown subscription product.")
        acct = _account_id(resource)
        if acct and acct != user.obfuscated_account_id:
            self._event("verify", user.id, ref, "rejected: account id mismatch")
            self.db.commit()
            raise ApiError(409, "purchase_owned_by_other_account",
                           "This Google Play purchase was made from a different account.")
        is_new = existing is None
        sub = existing or Subscription(user_id=user.id, product_id=product_id, purchase_token_reference=ref,
                                       purchase_token_encrypted=encrypt(token), status="PENDING")
        if is_new:
            self.db.add(sub)
        was_pro = sub.entitlement == ENTITLEMENT_PRO
        self._apply(sub, resource)
        self._acknowledge_if_needed(sub, token)
        self.db.flush()
        self._event("verify", user.id, ref, f"status={sub.status}")
        audit(self.db, user.id, "subscription_verified", "Subscription", sub.id, None,
              {"status": sub.status, "product_id": sub.product_id, "base_plan_id": sub.base_plan_id,
               "expiry_at": sub.expiry_at, "test": sub.test_purchase}, actor="billing")
        if sub.entitlement == ENTITLEMENT_PRO and not was_pro:
            track(self.db, user.id, "subscription_started", base_plan=sub.base_plan_id or "", test=sub.test_purchase)
        self.db.commit()
        return self.status(user) | {"verified_status": sub.status}

    # ---------------------------------------------------------------- sync
    def resync(self, sub: Subscription, source: str = "sync") -> str:
        """Re-read one subscription from Play. Returns an outcome string; never raises for transient errors."""
        token = decrypt(sub.purchase_token_encrypted)
        before_status, before_ent = sub.status, sub.entitlement
        try:
            resource = self.play.get_subscription(token)
        except PlayTokenInvalid:
            sub.status, sub.entitlement, sub.last_verified_at = "EXPIRED", "ENTITLEMENT_FREE", clock.utcnow()
            outcome = "token no longer valid -> EXPIRED"
        except PlayUnavailable:
            sub.entitlement = entitlements.entitlement_of(sub)  # bounded stale grace applies
            return "play unavailable; kept last verified state"
        else:
            self._apply(sub, resource)
            self._acknowledge_if_needed(sub, token)
            outcome = f"{before_status}->{sub.status}"
        self._track_transition(sub, before_status, before_ent)
        self._event(source, sub.user_id, sub.purchase_token_reference, outcome)
        return outcome

    def _track_transition(self, sub: Subscription, before_status: str, before_ent: str) -> None:
        if before_status == sub.status:
            if sub.status == "ACTIVE" and before_ent == ENTITLEMENT_PRO:
                return
        if sub.status == "CANCELED" and before_status != "CANCELED":
            track(self.db, sub.user_id, "subscription_canceled")
        if sub.status == "EXPIRED" and before_status != "EXPIRED":
            track(self.db, sub.user_id, "subscription_expired")
        if before_ent != sub.entitlement or before_status != sub.status:
            audit(self.db, sub.user_id, "subscription_changed", "Subscription", sub.id, {"status": before_status,
                  "entitlement": before_ent}, {"status": sub.status, "entitlement": sub.entitlement,
                  "expiry_at": sub.expiry_at}, actor="billing")

    def sync_user(self, user: User, tokens: list[dict] | None = None) -> dict:
        """Restore / re-sync: re-verify tokens the device reports, then refresh stored subscriptions."""
        errors = []
        for t in tokens or []:
            try:
                self.verify(user, t["purchase_token"], t["product_id"])
            except ApiError as e:
                errors.append(e.detail.get("code"))
        for sub in self.db.scalars(select(Subscription).where(Subscription.user_id == user.id,
                                                              Subscription.status.notin_(["REPLACED"]))):
            self.resync(sub)
        self.db.commit()
        return self.status(user) | ({"errors": errors} if errors else {})

    def status(self, user: User) -> dict:
        e = entitlements.current(self.db, user)
        return e.as_dict() | {"obfuscated_account_id": user.obfuscated_account_id,
                              "manage_url": f"https://play.google.com/store/account/subscriptions?package="
                                            f"{get_settings().play_package_name}"
                                            + (f"&sku={e.product_id}" if e.product_id else "")}

    # ---------------------------------------------------------------- RTDN
    def handle_rtdn(self, envelope: dict) -> dict:
        msg = envelope.get("message") or {}
        message_id = msg.get("messageId") or msg.get("message_id")
        try:
            data = json.loads(base64.b64decode(msg.get("data", "")).decode())
        except (ValueError, UnicodeDecodeError):
            return {"status": "ignored", "reason": "undecodable"}
        if data.get("packageName") != get_settings().play_package_name:
            return {"status": "ignored", "reason": "package mismatch"}
        if "testNotification" in data:
            self._event("rtdn", None, None, "test notification", "TEST", message_id)
            self.db.commit()
            return {"status": "ok", "test": True}
        voided = data.get("voidedPurchaseNotification")
        sn = data.get("subscriptionNotification")
        token = (sn or voided or {}).get("purchaseToken")
        if not token:
            return {"status": "ignored", "reason": "not a subscription notification"}
        ntype = RTDN_TYPES.get(int(sn["notificationType"]), str(sn["notificationType"])) if sn else "VOIDED"
        ref = sha256_hex(token)
        if message_id and self.db.scalar(select(BillingEvent.id).where(BillingEvent.message_id == message_id)):
            return {"status": "duplicate"}
        sub = self.db.scalar(select(Subscription).where(Subscription.purchase_token_reference == ref).with_for_update())
        if voided:
            if sub:
                before = sub.status
                sub.status, sub.entitlement = "REVOKED", "ENTITLEMENT_FREE"
                self._track_transition(sub, before, ENTITLEMENT_PRO)
            self._event("rtdn", sub.user_id if sub else None, ref, "voided -> REVOKED", ntype, message_id)
            self.db.commit()
            return {"status": "ok"}
        if sub is None:
            # Purchase we haven't seen (e.g. app closed before verify). Link via obfuscated account id.
            try:
                resource = self.play.get_subscription(token)
            except PlayUnavailable:
                raise ApiError(503, "play_unavailable", "retry")  # Pub/Sub will redeliver
            except PlayTokenInvalid:
                self._event("rtdn", None, ref, "unknown invalid token", ntype, message_id)
                self.db.commit()
                return {"status": "ignored"}
            acct = _account_id(resource) or ((resource.get("outOfAppPurchaseContext") or {})
                                             .get("expiredExternalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId")
            user = self.db.scalar(select(User).where(User.obfuscated_account_id == acct)) if acct else None
            if user is None:
                self._event("rtdn", None, ref, "unlinked purchase (no matching account yet)", ntype, message_id)
                self.db.commit()
                return {"status": "unlinked"}
            product = (resource.get("lineItems") or [{}])[0].get("productId") or sn.get("subscriptionId") or "unknown"
            sub = Subscription(user_id=user.id, product_id=product, purchase_token_reference=ref,
                               purchase_token_encrypted=encrypt(token), status="PENDING")
            self.db.add(sub)
            self._apply(sub, resource)
            self._acknowledge_if_needed(sub, token)
            self.db.flush()
            if sub.entitlement == ENTITLEMENT_PRO:
                track(self.db, user.id, "subscription_started", base_plan=sub.base_plan_id or "", test=sub.test_purchase)
            self._event("rtdn", user.id, ref, f"created status={sub.status}", ntype, message_id)
            self.db.commit()
            return {"status": "ok"}
        before_status = sub.status
        try:
            resource = self.play.get_subscription(decrypt(sub.purchase_token_encrypted))
        except PlayUnavailable:
            raise ApiError(503, "play_unavailable", "retry")
        except PlayTokenInvalid:
            sub.status, sub.entitlement = "EXPIRED", "ENTITLEMENT_FREE"
            resource = None
        before_ent = sub.entitlement
        if resource is not None:
            self._apply(sub, resource)
            self._acknowledge_if_needed(sub, decrypt(sub.purchase_token_encrypted))
        if ntype == "RENEWED" and sub.entitlement == ENTITLEMENT_PRO:
            track(self.db, sub.user_id, "subscription_renewed")
        self._track_transition(sub, before_status, before_ent)
        self._event("rtdn", sub.user_id, ref, f"{before_status}->{sub.status}", ntype, message_id)
        self.db.commit()
        return {"status": "ok"}


def resync_due(db: Session, limit: int = 200) -> int:
    """Job: refresh subscriptions that are near/after expiry, unacknowledged, or stale."""
    from datetime import timedelta
    now = clock.utcnow()
    svc = BillingService(db)
    subs = db.scalars(select(Subscription).where(
        Subscription.status.in_(["ACTIVE", "GRACE_PERIOD", "ON_HOLD", "PAUSED", "CANCELED", "PENDING"]))
        .where((Subscription.expiry_at <= now + timedelta(hours=24)) | (Subscription.acknowledged.is_(False))
               | (Subscription.last_verified_at <= now - timedelta(days=3)))
        .limit(limit)).all()
    for s in subs:
        svc.resync(s, source="job")
    db.commit()
    return len(subs)
