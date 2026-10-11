"""Settings and guards for internet-hosted (staging) deployments."""
from app.config import Settings, get_settings


def test_signup_allowlist(client):
    s = get_settings()
    s.allowed_signup_emails = "Me@Example.com, other@example.com"
    try:
        r = client.post("/auth/register", json={"email": "stranger@example.com", "password": "x" * 12})
        assert r.status_code == 403 and r.json()["detail"]["code"] == "signup_closed"
        assert client.post("/auth/register", json={"email": "me@example.com", "password": "x" * 12}).status_code == 201
    finally:
        s.allowed_signup_emails = ""
    assert client.post("/auth/register", json={"email": "anyone@example.com", "password": "x" * 12}).status_code == 201


def test_provider_database_urls_use_psycopg3():
    for url in ("postgres://u:p@db.host:5432/app", "postgresql://u:p@db.host:5432/app"):
        assert Settings(DATABASE_URL=url).database_url == "postgresql+psycopg://u:p@db.host:5432/app"
    keep = "postgresql+psycopg://u:p@h/app"
    assert Settings(DATABASE_URL=keep).database_url == keep


def test_staging_requires_real_secrets_but_allows_fake_billing():
    weak = Settings(APP_ENV="staging", BILLING_MODE="fake", JWT_SECRET="dev-only-change-me-dev-only-change-me")
    assert weak.is_hosted and not weak.is_prod
    assert any("JWT_SECRET" in p for p in weak.validate_for_prod())
    strong = Settings(APP_ENV="staging", BILLING_MODE="fake", JWT_SECRET="k" * 48, ACCOUNT_ID_HMAC_KEY="h" * 32,
                      TOKEN_ENCRYPTION_KEY="Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyMTI=")
    assert strong.validate_for_prod() == []
    prod = Settings(APP_ENV="prod", BILLING_MODE="fake", JWT_SECRET="k" * 48, ACCOUNT_ID_HMAC_KEY="h" * 32,
                    TOKEN_ENCRYPTION_KEY="Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyMTI=")
    assert any("BILLING_MODE" in p for p in prod.validate_for_prod())


def test_rtdn_rejects_unauthenticated_when_hosted(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "env", "staging")
    monkeypatch.setattr(s, "rtdn_shared_token", None)
    r = client.post("/billing/google/rtdn", json={"message": {"data": "e30=", "messageId": "1"}})
    assert r.status_code == 503


def test_fernet_key_without_padding_and_bad_key():
    from cryptography.fernet import Fernet
    key = Fernet.generate_key().decode()
    s = Settings(APP_ENV="staging", JWT_SECRET="k" * 48, ACCOUNT_ID_HMAC_KEY="h" * 32, TOKEN_ENCRYPTION_KEY=key.rstrip("="))
    assert s.token_encryption_key == key and s.validate_for_prod() == []
    bad = Settings(APP_ENV="staging", JWT_SECRET="k" * 48, ACCOUNT_ID_HMAC_KEY="h" * 32, TOKEN_ENCRYPTION_KEY="short")
    assert any("32 bytes" in p for p in bad.validate_for_prod())


def test_ai_model_override(monkeypatch):
    from app.services.plans import model_for
    assert model_for("free", "chat") == "gpt-4.1-mini"
    monkeypatch.setattr(get_settings(), "ai_model", "claude-haiku-4-5-20251001")
    assert model_for("free", "chat") == model_for("pro", "routine") == "claude-haiku-4-5-20251001"
