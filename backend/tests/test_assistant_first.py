"""Assistant-first features: Google Sheet log, spoken wake-up briefing, AI connection check."""
import base64
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.ai.llm import LLMUnavailable
from app.config import get_settings
from app.google import sheets
from tests.conftest import call, ist, say


def _id_token(email):
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")
    return f"x.{payload}.y"


class FakeGoogle:
    """Just enough of Google's OAuth + Sheets APIs, recorded for assertions."""

    def __init__(self):
        self.calls, self.values, self.appended, self.refresh_status = [], {}, [], 200
        self.sheet_exists = True
        self.tasks, self.notes, self.tabs = [], [], {"Tasks", "Log", "Notes"}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url))
        if url.startswith(sheets.TOKEN_URL):
            form = parse_qs(req.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600, "refresh_token": "rt-1",
                                                 "scope": "openid https://www.googleapis.com/auth/drive.file email",
                                                 "id_token": _id_token("ani@gmail.com")})
            if self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "at-2", "expires_in": 3600})
        if url.startswith(sheets.REVOKE_URL):
            return httpx.Response(200)
        if req.method == "POST" and url == sheets.SHEETS:
            self.sheet_exists = True
            return httpx.Response(200, json={"spreadsheetId": "S1", "spreadsheetUrl": "https://docs.google.com/S1"})
        if not self.sheet_exists:
            return httpx.Response(404, json={})
        path = urlparse(url).path
        if req.method == "GET" and "/values:batchGet" in path:
            return httpx.Response(200, json={"valueRanges": [{"values": [list(r) for r in self.tasks]},
                                                             {"values": [[n] for n in self.notes]}]})
        if req.method == "GET":
            return httpx.Response(200, json={"sheets": [{"properties": {"title": x}} for x in sorted(self.tabs)]})
        body = json.loads(req.content or b"{}")
        if path.endswith(":batchUpdate"):
            for r in body["requests"]:
                self.tabs.add(r["addSheet"]["properties"]["title"])
            return httpx.Response(200, json={})
        if req.method == "PUT" and path.endswith("Tasks%21A1"):
            self.tasks = [list(r) for r in body["values"]]
        if url.endswith(":append?valueInputOption=RAW&insertDataOption=INSERT_ROWS"):
            self.appended.extend(body["values"])
        elif req.method == "PUT":
            self.values[urlparse(url).path.rsplit("/", 1)[-1]] = body["values"]
        return httpx.Response(200, json={})


@pytest.fixture
def google(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "cid")
    monkeypatch.setattr(s, "google_client_secret", "secret")
    monkeypatch.setattr(s, "public_base_url", "https://exec.example.org")
    fake = FakeGoogle()
    sheets.set_transport(httpx.MockTransport(fake))
    sheets._tokens.clear()
    sheets._last_refresh.clear()
    monkeypatch.setattr(sheets, "RUN_INLINE", True)
    yield fake
    sheets.set_transport(None)
    sheets._tokens.clear()


def _connect(user, client):
    url = user.post("/google/connect-link").json()["url"]
    q = parse_qs(urlparse(url).query)
    assert q["scope"] == [sheets.SCOPE] and q["access_type"] == ["offline"]
    assert q["redirect_uri"] == ["https://exec.example.org/google/callback"]
    return client.get("/google/callback", params={"code": "c-1", "state": q["state"][0]})


def test_sheet_log_follows_every_change(user, client, google):
    assert user.get("/google/status").json() == {"connected": False, "available": True}
    page = _connect(user, client)
    assert page.status_code == 200 and "Connected" in page.text
    st = user.get("/google/status").json()
    assert st["connected"] and st["email"] == "ani@gmail.com" and st["sheet_url"] == "https://docs.google.com/S1"
    assert st["last_synced_at"] and st["error"] is None
    assert google.values["Log%21A1"] == [sheets.LOG_HEADER]

    user.post("/tasks", json={"title": "Finish the export model", "deadline": "2026-10-02"})
    tasks = google.values["Tasks%21A1"]
    assert tasks[0] == sheets.TASK_HEADER and tasks[1][:2] == ["T-1", "Finish the export model"]
    assert any(r[2] == "Added task" and r[3] == "Finish the export model" for r in google.appended)

    before = len(google.appended)
    user.patch("/tasks/T-1", json={"status": "Completed"})
    new_rows = google.appended[before:]
    assert len(new_rows) == 1 and new_rows[0][2] == "Updated task" and "Completed" in new_rows[0][3]
    assert google.values["Tasks%21A1"][1][3] == "Completed"


def test_chat_lands_in_the_log(user, client, google, fake_llm):
    _connect(user, client)
    fake_llm.push(call("create_task", title="call the bank"), say("Added it."))
    user.post("/ai/chat", json={"message": "remind me to call the bank"})
    whos = [(r[1], r[2]) for r in google.appended]
    assert ("You", "Said") in whos and ("Assistant", "Replied") in whos and ("Assistant", "Added task") in whos


def test_revoked_access_is_reported_not_raised(user, client, google):
    _connect(user, client)
    sheets._tokens.clear()
    google.refresh_status = 400
    assert user.post("/tasks", json={"title": "x task"}).status_code == 201
    assert "Reconnect" in user.get("/google/status").json()["error"]


def test_deleted_sheet_is_recreated(user, client, google):
    _connect(user, client)
    google.sheet_exists = False
    r = user.post("/google/sync").json()
    assert r["error"] is None and google.sheet_exists


def test_bad_state_and_disconnect(user, client, google):
    assert client.get("/google/callback", params={"code": "c", "state": "forged"}).status_code == 400
    _connect(user, client)
    assert user.delete("/google").status_code == 204
    assert any(u.startswith(sheets.REVOKE_URL) for _, u in google.calls)
    assert user.get("/google/status").json()["connected"] is False


def test_not_configured(user):
    r = user.post("/google/connect-link")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "google_not_configured"


def test_spoken_briefing(user):
    user.post("/tasks", json={"title": "Submit the grant", "deadline": "2026-09-29"})
    user.post("/tasks", json={"title": "Prepare slides", "deadline": "2026-10-01"})
    r = user.post("/ai/briefing").json()
    text = r["reply"]
    assert text.startswith("Good morning") and "2 open tasks" in text and "1 of them is overdue" in text
    assert "Submit the grant, which is overdue" in text and "Prepare slides, due today" in text
    assert "[T-" not in text and "What would you like to get done today?" in text
    assert user.get("/ai/messages").json()[-1]["content"] == text


def test_morning_notification_is_a_wake_check(user):
    from app.services import clock
    clock.freeze(ist(2026, 10, 1, 8, 5))
    n = [x for x in user.get("/notifications/pending").json()["notifications"] if x["kind"] == "morning"]
    assert n and n[0]["title"] == "Good morning! Are you up?"


def test_ai_check_explains_problems(user, fake_llm, monkeypatch):
    fake_llm.push(say("OK"))
    assert user.get("/ai/check").json()["ai"] == "ok"

    def fail(*a, **k):
        raise LLMUnavailable("provider returned HTTP 401: Incorrect API key provided")
    monkeypatch.setattr(fake_llm, "complete", fail)
    r = user.get("/ai/check").json()
    assert r["ai"] == "key_rejected" and "OPENAI_API_KEY" in r["message"]


@pytest.mark.parametrize("status,body,expect", [
    (400, [{"error": {"code": 400, "message": "models/gemini-x is not found", "status": "NOT_FOUND"}}], "is not found"),
    (429, {"error": {"message": "You exceeded your current quota"}}, "exceeded your current quota"),
    (401, {"error": "invalid key"}, "invalid key"),
    (502, "<html>Bad gateway</html>", "Bad gateway"),
])
def test_provider_errors_in_any_shape_are_reported(status, body, expect, monkeypatch):
    from app.ai import llm
    resp = httpx.Response(status, json=body) if not isinstance(body, str) else httpx.Response(status, text=body)
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: resp)
    with pytest.raises(LLMUnavailable) as e:
        llm.OpenAIClient("k", "https://example.org/v1", 5).complete("m", [{"role": "user", "content": "hi"}], None)
    assert f"HTTP {status}" in str(e.value) and expect in str(e.value)


def test_tool_schemas_are_portable_across_providers():
    from app.ai.tools import openai_schemas
    banned = {"anyOf", "additionalProperties", "default", "format", "exclusiveMinimum", "$ref", "title"}

    def walk(n, path):
        if isinstance(n, dict):
            for k, v in n.items():
                assert k not in banned or path.endswith("properties"), f"{k} at {path}"
                walk(v, f"{path}/{k}")
        elif isinstance(n, list):
            for v in n:
                walk(v, path)
    schemas = openai_schemas()
    for s in schemas:
        walk(s["function"]["parameters"], s["function"]["name"])
    create = next(s for s in schemas if s["function"]["name"] == "create_task")["function"]["parameters"]
    assert create["properties"]["deadline"]["type"] == "string" and "YYYY-MM-DD" in create["properties"]["deadline"]["description"]
    assert "title" in create["required"]
    # every required field must be described (Gemini rejects "requires unspecified property")
    def check_required(n):
        if isinstance(n, dict):
            for r in n.get("required", []):
                assert r in n.get("properties", {}), r
            for v in n.values():
                check_required(v)
        elif isinstance(n, list):
            for v in n:
                check_required(v)
    for s in schemas:
        check_required(s["function"]["parameters"])
    assert create["properties"]["title"]["type"] == "string"


def test_provider_extra_content_is_sent_back_with_tool_calls(user, fake_llm, monkeypatch):
    """Gemini 3 rejects a follow-up request unless each function call carries its thought_signature back."""
    from app.ai import llm
    sig = {"google": {"thought_signature": "sig-123"}}
    raw = httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "search_tasks", "arguments": "{}"}, "extra_content": sig}]}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2}})
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: raw)
    parsed = llm.OpenAIClient("k", "https://example.org/v1", 5).complete("m", [], None)
    assert parsed.tool_calls[0]["extra_content"] == sig

    fake_llm.push(llm.LLMResult(None, [{"id": "c1", "name": "search_tasks", "arguments": "{}", "extra_content": sig}]),
                  say("You have no tasks."))
    assert user.post("/ai/chat", json={"message": "what's open?"}).status_code == 200
    sent = [m for m in fake_llm.calls[-1]["messages"] if m.get("tool_calls")]
    assert sent and sent[-1]["tool_calls"][0]["extra_content"] == sig



def test_sheet_edits_flow_back_into_the_app(user, client, google, fake_llm):
    _connect(user, client)
    user.post("/tasks", json={"title": "Draft the investor memo", "deadline": "2026-10-05", "priority": "Medium"})
    row = google.tasks[1]
    assert row[0] == "T-1"
    # The person edits the sheet: marks it done, moves the deadline (typed as a date -> serial number),
    # adds a task in a new row, and writes a note for the assistant.
    row[3], row[5] = "done", 46301          # 46301 = 2026-10-06
    google.tasks.append(["", "Book flights to Bangalore", "", "", "High", "2026-10-20", "", "", "", "", ""])
    google.tasks.append(["T-1x", "", "", "", "", "", "", "", "", "", ""])  # junk ref: ignored
    google.notes = ["Investor meetings matter more than internal ones", "I work best before noon"]
    sheets._last_refresh.clear()

    today = user.get("/today").json()   # opening the app picks up the edits
    t1 = user.get("/tasks/T-1").json()
    assert t1["status"] == "Completed" and t1["deadline"] == "2026-10-06"
    titles = [t["title"] for t in user.get("/tasks", params={"include_closed": True}).json()]
    assert "Book flights to Bangalore" in titles
    assert [r[1] for r in google.tasks[1:]].count("Book flights to Bangalore") == 1  # written back with a ref
    assert any(r[0].startswith("T-") and r[1] == "Book flights to Bangalore" for r in google.tasks[1:])

    fake_llm.push(say("Noted."))
    user.post("/ai/chat", json={"message": "what should I focus on?"})
    system = fake_llm.calls[-1]["messages"][0]["content"]
    assert "Investor meetings matter more" in system and "I work best before noon" in system
    assert today is not None


def test_bad_sheet_edits_are_reported_not_fatal(user, client, google):
    _connect(user, client)
    user.post("/tasks", json={"title": "Pay the GST invoice"})
    google.tasks[1][3] = "someday maybe"
    sheets._last_refresh.clear()
    assert user.get("/today").status_code == 200
    err = user.get("/google/status").json()["error"]
    assert "unknown status" in err and "T-1" in err
    assert user.get("/tasks/T-1").json()["status"] == "Not Started"


def test_old_sheets_get_a_notes_tab(user, client, google):
    _connect(user, client)
    google.tabs.discard("Notes")
    user.post("/tasks", json={"title": "x thing"})
    sheets._last_refresh.clear()
    user.get("/today")
    assert "Notes" in google.tabs


def test_evening_check_in(user):
    from app.services import clock
    a = user.post("/tasks", json={"title": "Write the report"}).json()
    user.post("/tasks", json={"title": "Call the bank", "deadline": "2026-10-02"})
    user.patch(f"/tasks/{a['id']}", json={"status": "Completed"})
    clock.freeze(ist(2026, 10, 1, 19, 5))
    n = [x for x in user.get("/notifications/pending").json()["notifications"] if x["kind"] == "evening"]
    assert n and n[0]["title"] == "How did today go?"
    text = user.post("/ai/evening-briefing").json()["reply"]
    assert text.startswith("Good evening") and "finished 1 task: Write the report" in text
    assert "Due by tomorrow: Call the bank" in text and "[T-" not in text


def test_morning_mentions_yesterdays_leftovers(user):
    from app.services import clock
    t = user.post("/tasks", json={"title": "Draft the proposal"}).json()
    plan = user.post("/today/plan", json={"selections": [{"task": t["ref"], "minutes": 60}]}).json()
    user.post("/today/plan/confirm", json={"date": "2026-10-01", "blocks": plan["blocks"]})
    clock.freeze(ist(2026, 10, 2, 8, 0))
    text = user.post("/ai/briefing").json()["reply"]
    assert "Left over from yesterday: Draft the proposal" in text


def test_check_ins_happen_on_weekends_and_report_next_times(user):
    from app.services import clock
    clock.freeze(ist(2026, 10, 3, 7, 0))  # a Saturday, before the morning check-in
    r = user.get("/notifications/pending").json()
    assert r["routines"]["morning"].startswith("2026-10-03T08:00")
    assert r["routines"]["evening"].startswith("2026-10-03T19:00")
    clock.freeze(ist(2026, 10, 3, 8, 5))
    kinds = [n["kind"] for n in user.get("/notifications/pending").json()["notifications"]]
    assert "morning" in kinds
    # can be switched back to work days only
    assert user.post("/notifications/preferences", json={"checkins_every_day": "false"}).status_code == 200
    clock.freeze(ist(2026, 10, 3, 19, 5))
    assert "evening" not in [n["kind"] for n in user.get("/notifications/pending").json()["notifications"]]
