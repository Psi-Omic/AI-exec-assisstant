"""Play Store launch requirements: public policy pages, web account deletion, Play credentials, global AI cap."""
import base64
import json

import pytest

from app.billing.play import parse_service_account
from app.config import Settings, get_settings
from tests.conftest import call, say


def test_public_pages_render_with_operator_details(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "operator_name", "Ani <Jaiswal>")
    monkeypatch.setattr(s, "contact_email", "privacy@example.com")
    for path in ("/", "/privacy", "/terms", "/delete-account"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    page = client.get("/privacy").text
    assert "privacy@example.com" in page and "Ani &lt;Jaiswal&gt;" in page  # escaped
    assert "OpenAI" in page and "Google Play" in page


def test_web_account_deletion(client, user):
    form = "application/x-www-form-urlencoded"
    bad = client.post("/delete-account", content=f"email=ani%40example.com&password=wrong-password&confirm=yes",
                      headers={"content-type": form})
    assert bad.status_code == 401 and "incorrect" in bad.text
    unconfirmed = client.post("/delete-account", content="email=ani%40example.com&password=x",
                              headers={"content-type": form})
    assert unconfirmed.status_code == 400
    pw = user.password.replace(" ", "+")
    ok = client.post("/delete-account", content=f"email=ANI%40example.com&password={pw}&confirm=yes",
                     headers={"content-type": form})
    assert ok.status_code == 200 and "permanently deleted" in ok.text
    assert client.post("/auth/login", json={"email": "ani@example.com", "password": user.password}).status_code == 401


def test_paywall_links_use_public_base_url(user, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_base_url", "https://exec.example.org/")
    pw = user.get("/plans").json()["paywall"]
    assert pw["privacy_url"] == "https://exec.example.org/privacy" and pw["terms_url"] == "https://exec.example.org/terms"


def test_service_account_json_raw_or_base64():
    info = {"type": "service_account", "private_key": "k", "client_email": "a@b.iam.gserviceaccount.com"}
    raw = json.dumps(info)
    assert parse_service_account(raw) == info
    assert parse_service_account(base64.b64encode(raw.encode()).decode()) == info
    with pytest.raises(ValueError):
        parse_service_account(json.dumps({"type": "authorized_user"}))


def test_prod_requires_play_credentials_and_contact():
    base = dict(APP_ENV="prod", BILLING_MODE="google", JWT_SECRET="k" * 48, ACCOUNT_ID_HMAC_KEY="h" * 32,
                TOKEN_ENCRYPTION_KEY="Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyMTI=", RTDN_SHARED_TOKEN="t" * 32)
    problems = Settings(**base).validate_for_prod()
    assert any("PLAY_SERVICE_ACCOUNT" in p for p in problems) and any("CONTACT_EMAIL" in p for p in problems)
    ok = Settings(**base, PLAY_SERVICE_ACCOUNT_JSON="{}", CONTACT_EMAIL="a@b.c", PUBLIC_BASE_URL="https://x")
    assert ok.validate_for_prod() == []


def test_global_ai_cap(user, fake_llm, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_global_daily_calls", 1)
    fake_llm.push(say("hello"))
    assert user.post("/ai/chat", json={"message": "hi"}).status_code == 200
    r = user.post("/ai/chat", json={"message": "hi again"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "ai_busy"


def test_report_ai_output(user, client):
    r = user.post("/ai/report", json={"reason": "offensive", "excerpt": "bad reply", "message_id": 999999})
    assert r.status_code == 201
    assert user.post("/ai/report", json={"reason": "spam", "excerpt": "x"}).status_code == 422
    assert client.post("/ai/report", json={"reason": "other", "excerpt": "x"}).status_code == 401


def test_voice_chat_asks_for_short_spoken_replies(user, fake_llm):
    fake_llm.push(say("Done."))
    assert user.post("/ai/chat", json={"message": "hi", "voice": True}).status_code == 200
    assert "read aloud" in fake_llm.calls[-1]["messages"][0]["content"]
    fake_llm.push(say("Done."))
    user.post("/ai/chat", json={"message": "hi"})
    assert "read aloud" not in fake_llm.calls[-1]["messages"][0]["content"]
