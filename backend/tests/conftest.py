import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5432/assistant_test")
os.environ["APP_ENV"] = "test"
os.environ["BILLING_MODE"] = "fake"
os.environ["RTDN_SHARED_TOKEN"] = "rtdn-test-secret"
os.environ["OPENAI_API_KEY"] = ""

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.ai import llm  # noqa: E402
from app.ai.llm import LLMResult, LLMUnavailable  # noqa: E402
from app.billing import play  # noqa: E402
from app.database.session import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.security.ratelimit import limiter  # noqa: E402
from app.services import clock  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
START = datetime(2026, 10, 1, 8, 0, tzinfo=IST)  # Thursday


def ist(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST)


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    with engine().begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, capture_output=True,
                       text=True, env=os.environ.copy())
    assert r.returncode == 0, r.stderr
    yield


@pytest.fixture(autouse=True)
def clean(migrated_db):
    with engine().begin() as c:
        tables = [r[0] for r in c.execute(text("select tablename from pg_tables where schemaname='public' "
                                               "and tablename <> 'alembic_version'"))]
        c.execute(text("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE"))
    limiter.reset()
    clock.freeze(START)
    yield
    clock.freeze(None)
    llm.set_client(None)


@pytest.fixture
def fake_play():
    fp = play.FakePlayClient()
    play.set_play_client(fp)
    yield fp
    play.set_play_client(None)


class FakeLLM:
    def __init__(self):
        self.steps = []
        self.calls = []
        self.fail = False

    def push(self, *steps):
        self.steps.extend(steps)

    def complete(self, model, messages, tools):
        self.calls.append({"model": model, "messages": [dict(m) for m in messages], "tools": tools})
        if self.fail:
            raise LLMUnavailable("simulated outage")
        step = self.steps.pop(0)
        return step(messages) if callable(step) else step


def call(name, **args):
    return LLMResult(None, [{"id": "c" + uuid.uuid4().hex[:8], "name": name, "arguments": json.dumps(args, default=str)}],
                     tokens_in=500, tokens_out=40)


def say(text):
    return LLMResult(text, [], tokens_in=600, tokens_out=30)


def last_tool(messages):
    return json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])


@pytest.fixture
def fake_llm():
    f = FakeLLM()
    llm.set_client(f)
    return f


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=True)


class U:
    """A registered user with auth headers."""

    def __init__(self, client, email, tz="Asia/Kolkata", password="correct horse battery"):
        r = client.post("/auth/register", json={"email": email, "password": password, "timezone": tz})
        assert r.status_code == 201, r.text
        self.client = client
        self.body = r.json()
        self.refresh = self.body["refresh_token"]
        self.h = {"Authorization": f"Bearer {self.body['access_token']}"}
        self.id = self.body["user"]["id"]
        self.password = password

    def _req(self, method, path, headers=None, **kw):
        """Like the mobile client: on an expired access token, refresh once and retry."""
        r = self.client.request(method, path, headers={**self.h, **(headers or {})}, **kw)
        if r.status_code == 401 and r.json().get("detail", {}).get("code") == "invalid_token":
            rr = self.client.post("/auth/refresh", json={"refresh_token": self.refresh})
            if rr.status_code == 200:
                self.refresh = rr.json()["refresh_token"]
                self.h = {"Authorization": f"Bearer {rr.json()['access_token']}"}
                r = self.client.request(method, path, headers={**self.h, **(headers or {})}, **kw)
        return r

    def get(self, path, **kw):
        return self._req("GET", path, **kw)

    def post(self, path, json=None, headers=None, **kw):
        return self._req("POST", path, json=json, headers=headers, **kw)

    def patch(self, path, json=None, **kw):
        return self._req("PATCH", path, json=json, **kw)

    def delete(self, path, json=None, **kw):
        return self._req("DELETE", path, json=json, **kw)

    @property
    def account_id(self):
        return self.get("/subscription").json()["obfuscated_account_id"]


@pytest.fixture
def user(client):
    return U(client, "ani@example.com")


@pytest.fixture
def other(client):
    return U(client, "mallory@example.com")


def play_resource(account_id, state="SUBSCRIPTION_STATE_ACTIVE", expiry=None, product="pro_subscription",
                  base_plan="monthly", ack="ACKNOWLEDGEMENT_STATE_PENDING", auto_renew=True, linked=None):
    expiry = expiry or (clock.utcnow() + timedelta(days=30))
    r = {"kind": "androidpublisher#subscriptionPurchaseV2", "startTime": clock.utcnow().isoformat().replace("+00:00", "Z"),
         "regionCode": "IN", "subscriptionState": state, "latestOrderId": "GPA.1234-5678",
         "acknowledgementState": ack, "externalAccountIdentifiers": {"obfuscatedExternalAccountId": account_id},
         "lineItems": [{"productId": product, "expiryTime": expiry.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "autoRenewingPlan": {"autoRenewEnabled": auto_renew},
                        "offerDetails": {"basePlanId": base_plan}}], "testPurchase": {}}
    if linked:
        r["linkedPurchaseToken"] = linked
    return r


def make_pro(u, fake_play, token="tok-pro-" + "x" * 20):
    fake_play.put(token, play_resource(u.account_id))
    r = u.post("/subscription/google/verify", json={"purchase_token": token, "product_id": "pro_subscription"})
    assert r.status_code == 200, r.text
    assert r.json()["entitlement"] == "ENTITLEMENT_PRO"
    return token
