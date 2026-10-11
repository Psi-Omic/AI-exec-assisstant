"""Billing and entitlement tests (spec section 23.1 / 23.2)."""
import base64
import json
from datetime import timedelta

from sqlalchemy import select

from app.database.session import SessionLocal
from app.models import BillingEvent, Subscription
from app.services import clock
from tests.conftest import U, make_pro, play_resource

TOKEN = "purchase-token-" + "a" * 30
PID = "pro_subscription"


def verify(u, token=TOKEN, product=PID):
    return u.post("/subscription/google/verify", json={"purchase_token": token, "product_id": product})


def rtdn(client, token, ntype, message_id, package="app.execassist", secret="rtdn-test-secret"):
    data = {"version": "1.0", "packageName": package, "eventTimeMillis": "1",
            "subscriptionNotification": {"version": "1.0", "notificationType": ntype, "purchaseToken": token,
                                         "subscriptionId": PID}}
    env = {"message": {"data": base64.b64encode(json.dumps(data).encode()).decode(), "messageId": message_id},
           "subscription": "projects/x/subscriptions/play"}
    return client.post(f"/billing/google/rtdn?token={secret}", json=env)


def test_successful_purchase_grants_pro_and_acknowledges(user, fake_play):
    assert user.get("/features").json()["tier"] == "free"
    fake_play.put(TOKEN, play_resource(user.account_id))
    r = verify(user).json()
    assert r["entitlement"] == "ENTITLEMENT_PRO" and r["base_plan_id"] == "monthly" and r["auto_renewing"]
    assert fake_play.acks == [TOKEN]
    assert user.get("/features").json()["features"]["meeting_brief"] is True
    with SessionLocal() as db:
        s = db.scalar(select(Subscription))
        assert s.acknowledged and TOKEN not in s.purchase_token_encrypted and s.purchase_token_reference != TOKEN


def test_pending_purchase_grants_nothing(user, fake_play):
    fake_play.put(TOKEN, play_resource(user.account_id, state="SUBSCRIPTION_STATE_PENDING"))
    assert verify(user).json()["entitlement"] == "ENTITLEMENT_FREE"
    assert fake_play.acks == []  # only acknowledge once payment is complete


def test_invalid_or_foreign_token_never_grants(client, user, other, fake_play):
    assert verify(user, token="never-issued-token-xxxxxxxx").status_code == 400
    # purchase made from another account (obfuscatedAccountId mismatch)
    fake_play.put(TOKEN, play_resource(other.account_id))
    r = verify(user)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "purchase_owned_by_other_account"
    assert user.get("/features").json()["tier"] == "free"
    # the rightful owner verifies; now nobody else can claim the same token
    assert verify(other).json()["entitlement"] == "ENTITLEMENT_PRO"
    assert verify(user).status_code == 409
    assert user.get("/features").json()["tier"] == "free"
    assert verify(user, product="not_a_product").status_code == 422


def test_duplicate_verification_is_idempotent(user, fake_play):
    fake_play.put(TOKEN, play_resource(user.account_id))
    for _ in range(3):
        assert verify(user).json()["entitlement"] == "ENTITLEMENT_PRO"
    with SessionLocal() as db:
        assert len(db.scalars(select(Subscription)).all()) == 1


def test_cancellation_keeps_access_until_expiry(client, user, fake_play):
    expiry = clock.utcnow() + timedelta(days=10)
    fake_play.put(TOKEN, play_resource(user.account_id, expiry=expiry))
    verify(user)
    fake_play.put(TOKEN, play_resource(user.account_id, state="SUBSCRIPTION_STATE_CANCELED", expiry=expiry,
                                       auto_renew=False, ack="ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"))
    assert rtdn(client, TOKEN, 3, "m-cancel").json()["status"] == "ok"
    s = user.get("/subscription").json()
    assert s["entitlement"] == "ENTITLEMENT_PRO" and s["status"] == "CANCELED" and not s["auto_renewing"]
    clock.advance(days=11)
    assert user.get("/features").json()["tier"] == "free"  # entitlement ended when the paid period ended


def test_renewal_via_rtdn_extends_expiry(client, user, fake_play):
    expiry = clock.utcnow() + timedelta(days=2)
    fake_play.put(TOKEN, play_resource(user.account_id, expiry=expiry))
    verify(user)
    new_expiry = expiry + timedelta(days=30)
    fake_play.put(TOKEN, play_resource(user.account_id, expiry=new_expiry, ack="ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"))
    rtdn(client, TOKEN, 2, "m-renew")
    clock.advance(days=5)
    assert user.get("/features").json()["tier"] == "pro"
    assert rtdn(client, TOKEN, 2, "m-renew").json()["status"] == "duplicate"  # Pub/Sub redelivery


def test_expired_returns_to_free(client, user, fake_play):
    fake_play.put(TOKEN, play_resource(user.account_id))
    verify(user)
    fake_play.put(TOKEN, play_resource(user.account_id, state="SUBSCRIPTION_STATE_EXPIRED",
                                       expiry=clock.utcnow() - timedelta(minutes=1)))
    rtdn(client, TOKEN, 13, "m-exp")
    assert user.get("/features").json()["tier"] == "free"
    r = user.get("/meetings/does-not-matter/brief")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "pro_required"


def test_grace_period_keeps_pro_hold_removes_it(client, user, fake_play):
    fake_play.put(TOKEN, play_resource(user.account_id))
    verify(user)
    fake_play.put(TOKEN, play_resource(user.account_id, state="SUBSCRIPTION_STATE_IN_GRACE_PERIOD",
                                       expiry=clock.utcnow() + timedelta(days=3)))
    rtdn(client, TOKEN, 6, "m-grace")
    s = user.get("/subscription").json()
    assert s["entitlement"] == "ENTITLEMENT_PRO" and s["needs_attention"] == "payment_issue"
    fake_play.put(TOKEN, play_resource(user.account_id, state="SUBSCRIPTION_STATE_ON_HOLD",
                                       expiry=clock.utcnow() - timedelta(hours=1)))
    rtdn(client, TOKEN, 5, "m-hold")
    s = user.get("/subscription").json()
    assert s["entitlement"] == "ENTITLEMENT_FREE" and s["needs_attention"] == "payment_issue"
    fake_play.put(TOKEN, play_resource(user.account_id))
    rtdn(client, TOKEN, 1, "m-recovered")
    assert user.get("/features").json()["tier"] == "pro"


def test_restore_on_second_device(client, user, fake_play):
    fake_play.put(TOKEN, play_resource(user.account_id))
    # purchase completed but the app died before calling verify; the RTDN arrives first
    assert rtdn(client, TOKEN, 4, "m-purchased").json()["status"] == "ok"
    assert user.get("/features").json()["tier"] == "pro"
    # new device, same account: sign in and restore with what queryPurchasesAsync() returns
    login = client.post("/auth/login", json={"email": "ani@example.com", "password": user.password}).json()
    h = {"Authorization": f"Bearer {login['access_token']}"}
    r = client.post("/subscription/sync", json={"purchases": [{"purchase_token": TOKEN, "product_id": PID}]}, headers=h)
    assert r.json()["entitlement"] == "ENTITLEMENT_PRO"
    # a different account on the same phone cannot restore someone else's purchase
    stranger = U(client, "stranger@example.com")
    r = stranger.post("/subscription/sync", json={"purchases": [{"purchase_token": TOKEN, "product_id": PID}]}).json()
    assert r["entitlement"] == "ENTITLEMENT_FREE" and r["errors"] == ["purchase_owned_by_other_account"]


def test_upgrade_replaces_old_token(user, fake_play):
    fake_play.put(TOKEN, play_resource(user.account_id, base_plan="monthly"))
    verify(user)
    new = "purchase-token-annual-" + "b" * 20
    fake_play.put(new, play_resource(user.account_id, base_plan="annual", expiry=clock.utcnow() + timedelta(days=365),
                                     linked=TOKEN))
    assert verify(user, token=new).json()["base_plan_id"] == "annual"
    with SessionLocal() as db:
        statuses = sorted(s.status for s in db.scalars(select(Subscription)))
        assert statuses == ["ACTIVE", "REPLACED"]


def test_play_outage_uses_bounded_stale_grace(user, fake_play):
    expiry = clock.utcnow() + timedelta(days=1)
    fake_play.put(TOKEN, play_resource(user.account_id, expiry=expiry))
    verify(user)
    fake_play.unavailable = True
    assert user.post("/subscription/sync", json={}).json()["entitlement"] == "ENTITLEMENT_PRO"
    clock.advance(days=1, hours=12)  # past expiry, renewal not confirmable, within 24h stale grace
    assert user.get("/features").json()["tier"] == "pro"
    clock.advance(hours=13)  # beyond the bounded grace -> Free
    assert user.get("/features").json()["tier"] == "free"
    assert verify(user, token="fresh-token-" + "c" * 20).status_code == 503  # never grants while unverifiable


def test_rtdn_requires_authentication_and_package(client, user, fake_play):
    assert rtdn(client, TOKEN, 4, "m1", secret="wrong").status_code == 401
    assert rtdn(client, TOKEN, 4, "m2", package="com.evil").json()["status"] == "ignored"
    with SessionLocal() as db:
        assert db.scalars(select(BillingEvent)).all() == []


def test_voided_purchase_revokes(client, user, fake_play):
    make_pro(user, fake_play, token=TOKEN)
    data = {"packageName": "app.execassist", "voidedPurchaseNotification": {"purchaseToken": TOKEN, "productType": 1}}
    env = {"message": {"data": base64.b64encode(json.dumps(data).encode()).decode(), "messageId": "v1"}}
    client.post("/billing/google/rtdn?token=rtdn-test-secret", json=env)
    assert user.get("/features").json()["tier"] == "free"


def test_client_cannot_grant_itself_pro(user):
    user.patch("/me", json={"display_name": "x"})
    for body in ({"entitlement": "ENTITLEMENT_PRO"}, {"tier": "pro"}):
        assert user.patch("/me", json=body).status_code == 422
    assert user.get("/features").json()["tier"] == "free"
    r = user.post("/ai/morning-plan")
    assert r.status_code == 403


def test_expired_account_switch_does_not_leak(client, user, other, fake_play):
    make_pro(user, fake_play, token=TOKEN)
    assert other.get("/features").json()["tier"] == "free"
    assert other.get("/subscription").json()["product_id"] is None
