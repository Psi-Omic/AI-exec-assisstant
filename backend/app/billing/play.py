"""Google Play Developer API adapter (androidpublisher v3).

Uses purchases.subscriptionsv2.get for state (purchases.subscriptions.get is deprecated) and
purchases.subscriptions.acknowledge to acknowledge new purchases within the 3-day window.
Authentication: a Google Cloud service account that has been granted access in Play Console.
"""
from __future__ import annotations

import threading
from typing import Protocol
from urllib.parse import quote

from ..config import get_settings

API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"


class PlayTokenInvalid(Exception):
    """Play says the token is unknown / invalid (HTTP 400/404/410): never grant."""


class PlayUnavailable(Exception):
    """Transient failure (network, 5xx, quota): keep last verified state, retry later."""


class PlayClient(Protocol):
    def get_subscription(self, token: str) -> dict: ...
    def acknowledge(self, product_id: str, token: str) -> None: ...


class GooglePlayClient:
    def __init__(self, package_name: str, service_account_file: str | None = None, service_account_info: dict | None = None):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account

        if service_account_info is not None:
            creds = service_account.Credentials.from_service_account_info(service_account_info, scopes=[SCOPE])
        else:
            creds = service_account.Credentials.from_service_account_file(service_account_file, scopes=[SCOPE])
        self.session = AuthorizedSession(creds)
        self.package = package_name

    def _call(self, method: str, url: str, **kw):
        import requests

        try:
            r = self.session.request(method, url, timeout=20, **kw)
        except requests.RequestException as exc:
            raise PlayUnavailable(type(exc).__name__) from exc
        if r.status_code in (400, 404, 410):
            raise PlayTokenInvalid(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise PlayUnavailable(f"HTTP {r.status_code}")
        return r

    def get_subscription(self, token: str) -> dict:
        return self._call("GET", f"{API}/{quote(self.package)}/purchases/subscriptionsv2/tokens/{quote(token, safe='')}").json()

    def acknowledge(self, product_id: str, token: str) -> None:
        self._call("POST", f"{API}/{quote(self.package)}/purchases/subscriptions/{quote(product_id)}/tokens/"
                           f"{quote(token, safe='')}:acknowledge", json={})


class FakePlayClient:
    """In-memory Play used by tests and local development (BILLING_MODE=fake). Never enabled in prod."""

    def __init__(self) -> None:
        self.subs: dict[str, dict] = {}
        self.acks: list[str] = []
        self.unavailable = False
        self._lock = threading.Lock()

    def put(self, token: str, resource: dict) -> None:
        with self._lock:
            self.subs[token] = resource

    def get_subscription(self, token: str) -> dict:
        if self.unavailable:
            raise PlayUnavailable("simulated outage")
        with self._lock:
            if token not in self.subs:
                raise PlayTokenInvalid("unknown token")
            return dict(self.subs[token])

    def acknowledge(self, product_id: str, token: str) -> None:
        if self.unavailable:
            raise PlayUnavailable("simulated outage")
        with self._lock:
            self.acks.append(token)
            if token in self.subs:
                self.subs[token]["acknowledgementState"] = "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"


_client: PlayClient | None = None


def parse_service_account(value: str) -> dict:
    """Accept the key file's JSON as-is, or base64-encoded (easier to paste into some dashboards)."""
    import base64
    import json

    v = value.strip()
    if not v.startswith("{"):
        v = base64.b64decode(v).decode()
    info = json.loads(v)
    if info.get("type") != "service_account" or "private_key" not in info:
        raise ValueError("PLAY_SERVICE_ACCOUNT_JSON is not a service account key")
    return info


def get_play_client() -> PlayClient:
    global _client
    if _client is None:
        s = get_settings()
        if s.billing_mode == "google":
            if s.play_service_account_json:
                _client = GooglePlayClient(s.play_package_name, service_account_info=parse_service_account(s.play_service_account_json))
            elif s.play_service_account_file:
                _client = GooglePlayClient(s.play_package_name, str(s.play_service_account_file))
            else:
                raise RuntimeError("PLAY_SERVICE_ACCOUNT_JSON or PLAY_SERVICE_ACCOUNT_FILE is required when BILLING_MODE=google")
        else:
            _client = FakePlayClient()
    return _client


def set_play_client(client: PlayClient | None) -> None:
    global _client
    _client = client
