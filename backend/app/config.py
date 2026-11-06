"""Settings from environment variables. All secrets live only on the server."""
from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # dev | test | staging | prod. staging = hosted on the internet with real secrets but fake Play billing
    # (personal/demo deployments before the app is on Google Play).
    env: str = Field("dev", alias="APP_ENV")
    database_url: str = Field("postgresql+psycopg://postgres@127.0.0.1:5432/assistant", alias="DATABASE_URL")

    # auth
    jwt_secret: str = Field("dev-only-change-me-dev-only-change-me", alias="JWT_SECRET")
    access_token_minutes: int = Field(15, alias="ACCESS_TOKEN_MINUTES")
    refresh_token_days: int = Field(60, alias="REFRESH_TOKEN_DAYS")
    account_id_hmac_key: str = Field("dev-only-obfuscation-key", alias="ACCOUNT_ID_HMAC_KEY")
    # Fernet key used to encrypt stored Play purchase tokens (generate with Fernet.generate_key())
    token_encryption_key: str = Field("", alias="TOKEN_ENCRYPTION_KEY")

    # AI
    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY")
    openai_base_url: str = Field("https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    # Use one model for every tier and purpose, overriding plans.json (e.g. a Claude model through Anthropic's
    # OpenAI-compatible endpoint: OPENAI_BASE_URL=https://api.anthropic.com/v1, AI_MODEL=claude-haiku-4-5-20251001).
    ai_model: str | None = Field(None, alias="AI_MODEL")
    # Optional: "low"/"medium"/"high" (some models also accept "minimal"/"none"). Lower = faster, cheaper replies.
    ai_reasoning_effort: str | None = Field(None, alias="AI_REASONING_EFFORT")
    llm_timeout_seconds: float = Field(60, alias="LLM_TIMEOUT_SECONDS")
    llm_max_tool_rounds: int = Field(8, alias="LLM_MAX_TOOL_ROUNDS")
    history_messages: int = Field(16, alias="HISTORY_MESSAGES")
    summarize_after_messages: int = Field(40, alias="SUMMARIZE_AFTER_MESSAGES")

    # plans / limits
    plan_config_path: Path | None = Field(None, alias="PLAN_CONFIG_PATH")
    entitlement_stale_grace_hours: int = Field(24, alias="ENTITLEMENT_STALE_GRACE_HOURS")

    # Google Play
    billing_mode: str = Field("fake", alias="BILLING_MODE")  # google | fake
    play_package_name: str = Field("app.execassist", alias="PLAY_PACKAGE_NAME")
    play_service_account_file: Path | None = Field(None, alias="PLAY_SERVICE_ACCOUNT_FILE")
    # Alternative to the file: the service account key JSON itself (raw or base64) in an environment variable.
    play_service_account_json: str | None = Field(None, alias="PLAY_SERVICE_ACCOUNT_JSON")
    rtdn_audience: str | None = Field(None, alias="RTDN_AUDIENCE")
    rtdn_service_account_email: str | None = Field(None, alias="RTDN_SERVICE_ACCOUNT_EMAIL")
    rtdn_shared_token: str | None = Field(None, alias="RTDN_SHARED_TOKEN")

    # abuse controls
    auth_rate_per_minute: int = Field(10, alias="AUTH_RATE_PER_MINUTE")
    ai_rate_per_minute: int = Field(12, alias="AI_RATE_PER_MINUTE")
    api_rate_per_minute: int = Field(240, alias="API_RATE_PER_MINUTE")

    enable_scheduler: bool = Field(False, alias="ENABLE_SCHEDULER")

    # Safety net for the AI bill: max LLM calls across ALL users in any rolling 24 hours (0 = no global cap).
    ai_global_daily_calls: int = Field(0, alias="AI_GLOBAL_DAILY_CALLS")

    # Public web pages (privacy policy, terms, account deletion) served by this backend.
    public_base_url: str | None = Field(None, alias="PUBLIC_BASE_URL")  # e.g. https://your-service.onrender.com
    operator_name: str = Field("", alias="OPERATOR_NAME")  # who runs the service, shown in the policy
    contact_email: str = Field("", alias="CONTACT_EMAIL")  # privacy / support contact

    # Google Sheet log: an OAuth client (type "Web application") from Google Cloud. Redirect URI must be
    # <PUBLIC_BASE_URL>/google/callback. Only the drive.file scope is used (files this app creates).
    google_client_id: str | None = Field(None, alias="GOOGLE_OAUTH_CLIENT_ID")
    google_client_secret: str | None = Field(None, alias="GOOGLE_OAUTH_CLIENT_SECRET")

    # Comma-separated emails allowed to create accounts. Empty = anyone may sign up.
    # Set this on a personal deployment so strangers can't register and spend your AI budget.
    allowed_signup_emails: str = Field("", alias="ALLOWED_SIGNUP_EMAILS")

    @field_validator("openai_api_key", "openai_base_url", "ai_model", "ai_reasoning_effort", mode="before")
    @classmethod
    def _trim(cls, v):
        # Values pasted into hosting dashboards often carry an invisible space or line break.
        return v.strip() if isinstance(v, str) else v

    @field_validator("database_url")
    @classmethod
    def _use_psycopg3(cls, v: str) -> str:
        # Hosting providers hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg (v3) driver named.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("token_encryption_key")
    @classmethod
    def _pad_fernet_key(cls, v: str) -> str:
        # Accept keys pasted without their trailing "=" padding (some CLIs and dashboards strip it).
        v = v.strip()
        return v + "=" * (-len(v) % 4) if v else v

    @property
    def signup_allowlist(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_signup_emails.split(",") if e.strip()}

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    @property
    def is_hosted(self) -> bool:
        """Reachable from the internet (staging or prod): real secrets required, API docs off."""
        return self.env in ("staging", "prod")

    def validate_for_prod(self) -> list[str]:
        problems = []
        if "dev-only" in self.jwt_secret or len(self.jwt_secret) < 32:
            problems.append("JWT_SECRET must be a random value of 32+ characters")
        if "dev-only" in self.account_id_hmac_key:
            problems.append("ACCOUNT_ID_HMAC_KEY must be set")
        if not self.token_encryption_key:
            problems.append("TOKEN_ENCRYPTION_KEY must be set (Fernet key)")
        else:
            try:
                if len(base64.urlsafe_b64decode(self.token_encryption_key)) != 32:
                    raise ValueError
            except ValueError:
                problems.append("TOKEN_ENCRYPTION_KEY must be 32 bytes, URL-safe base64 (a Fernet key)")
        if not self.is_prod:
            return problems
        if self.billing_mode != "google":
            problems.append("BILLING_MODE must be 'google' in production")
        elif not (self.play_service_account_file or self.play_service_account_json):
            problems.append("Set PLAY_SERVICE_ACCOUNT_JSON (or PLAY_SERVICE_ACCOUNT_FILE) for Google Play verification")
        if not self.contact_email or not self.public_base_url:
            problems.append("Set CONTACT_EMAIL and PUBLIC_BASE_URL (used by the privacy policy and paywall links)")
        if not (self.rtdn_audience or self.rtdn_shared_token):
            problems.append("Set RTDN_AUDIENCE (preferred) or RTDN_SHARED_TOKEN to authenticate Play notifications")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
