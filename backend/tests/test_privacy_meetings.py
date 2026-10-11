import logging

from sqlalchemy import func, select

from app.database.session import SessionLocal
from app.main import JsonFormatter
from app.models import AnalyticsEvent, AuditEvent, Subscription, Task, User
from tests.conftest import make_pro


def test_export_contains_data_but_no_secrets(user, fake_play):
    user.post("/tasks", json={"title": "Private thing"})
    make_pro(user, fake_play)
    data = user.get("/me/export").json()
    assert data["tasks"][0]["title"] == "Private thing"
    assert "purchase_token_encrypted" not in data["subscriptions"][0]
    assert "password_hash" not in data["user"]


def test_delete_account_removes_everything(client, user, other, fake_play):
    user.post("/tasks", json={"title": "Delete me"})
    other.post("/tasks", json={"title": "Keep me"})
    make_pro(user, fake_play)
    assert user.delete("/me", json={"password": "wrong password!", "confirm": True}).status_code == 403
    r = user.delete("/me", json={"password": user.password, "confirm": True}).json()
    assert r["status"] == "deleted" and "Google Play" in r["subscription_notice"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1
        assert [t.title for t in db.scalars(select(Task))] == ["Keep me"]
        assert db.scalar(select(func.count()).select_from(Subscription)) == 0
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.user_id.is_not(None))) == \
            db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.user_id == other.id))
        assert db.scalar(select(func.count()).select_from(AnalyticsEvent).where(AnalyticsEvent.name == "account_deleted")) == 1
    assert client.post("/auth/login", json={"email": "ani@example.com", "password": user.password}).status_code == 401


def test_logs_redact_tokens():
    rec = logging.LogRecord("x", logging.INFO, "", 0, 'Authorization: Bearer abc.def.ghi "purchase_token": "secret123"',
                            None, None)
    out = JsonFormatter().format(rec)
    assert "abc.def.ghi" not in out and "secret123" not in out and "[REDACTED]" in out


def test_meeting_brief_is_grounded(user, fake_play):
    make_pro(user, fake_play)
    p = user.post("/projects", json={"name": "Export Forecasting"}).json()
    user.post("/tasks", json={"title": "Finish export forecasting model", "project_id": p["id"], "deadline": "2026-10-02"})
    user.post("/tasks", json={"title": "Buy groceries"})
    user.post("/documents", json={"title": "Forecast methodology", "path_or_url": "https://docs.example.com/fm",
                                  "project_id": p["id"]})
    user.post("/calendar/sync", json={"window_start": "2026-09-20T00:00:00+05:30", "window_end": "2026-10-10T00:00:00+05:30",
                                      "events": [
                                          {"event_id": "old", "title": "Export Forecasting review",
                                           "start": "2026-09-24T11:00:00+05:30", "end": "2026-09-24T12:00:00+05:30"},
                                          {"event_id": "new", "title": "Export Forecasting review",
                                           "start": "2026-10-01T11:00:00+05:30", "end": "2026-10-01T12:00:00+05:30",
                                           "attendees": ["divya@example.com"]}]})
    user.post("/meetings/M-1/notes", json={"notes": "Decision: use ARIMA baseline\nAction: share export data by Friday"})
    b = user.get("/meetings/M-2/brief").json()
    brief = b["brief"]
    assert "use ARIMA baseline [M-1]" in brief and "share export data" in brief and "T-1" in brief
    assert "Forecast methodology" in brief and "groceries" not in brief.lower()
    assert b["found_context"] and b["suggestions"]["label"].startswith("Suggestions")
    empty = user.post("/calendar/sync", json={"window_start": "2026-10-05T00:00:00+05:30",
                                              "window_end": "2026-10-06T00:00:00+05:30",
                                              "events": [{"event_id": "x", "title": "Coffee with Priya",
                                                          "start": "2026-10-05T10:00:00+05:30",
                                                          "end": "2026-10-05T10:30:00+05:30"}]})
    assert empty.status_code == 200
    nb = user.get("/meetings/M-3/brief").json()
    assert not nb["found_context"] and "No related projects" in nb["brief"] and nb["facts"]["tasks"] == []
