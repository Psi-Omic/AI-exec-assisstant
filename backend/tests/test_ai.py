from sqlalchemy import select

from app.database.session import SessionLocal
from app.models import AIRequest
from app.services import clock
from tests.conftest import call, ist, last_tool, make_pro, say


def test_natural_language_task_creation_with_subtasks(user, fake_llm):
    fake_llm.push(
        call("create_task", title="Finish the export model", deadline="2026-10-02", estimate_minutes=240,
             subtasks=["data cleaning", "modelling", "validation"]),
        lambda m: say(f"Added {last_tool(m)['result']['task']['ref']} with 3 subtasks, due Friday."))
    r = user.post("/ai/chat", json={"message": "Finish the export model by Friday, about 4 hours, and break it into "
                                               "data cleaning, modelling and validation."})
    assert r.status_code == 200, r.text
    assert "T-1" in r.json()["reply"] and r.json()["tools_used"] == ["create_task"]
    t = user.get("/tasks/T-1").json()
    assert t["deadline"] == "2026-10-02" and t["estimate_minutes"] == 240 and len(t["subtasks"]) == 3
    # the system prompt carried today's date and the calendar for resolving "Friday"
    system = fake_llm.calls[0]["messages"][0]["content"]
    assert "Fri 2026-10-02" in system and "Asia/Kolkata" in system
    assert fake_llm.calls[0]["model"] == "gpt-4.1-mini"  # free tier -> small model


def test_assistant_cannot_duplicate_or_silently_change_deadline(user, fake_llm):
    user.post("/tasks", json={"title": "Submit grant", "deadline": "2026-10-05"})
    fake_llm.push(call("create_task", title="submit the grant"), lambda m: say(str(last_tool(m)["result"]["status"])))
    assert user.post("/ai/chat", json={"message": "add submit the grant"}).json()["reply"] == "possible_duplicate"
    fake_llm.push(call("update_task", task="T-1", changes={"deadline": "2026-10-09"}),
                  lambda m: say(last_tool(m)["result"]["status"]))
    assert user.post("/ai/chat", json={"message": "push the grant"}).json()["reply"] == "needs_confirmation"
    assert user.get("/tasks/T-1").json()["deadline"] == "2026-10-05"
    fake_llm.push(call("update_task", task="T-1", changes={"deadline": "2026-10-09"}, confirm_deadline_change=True),
                  say("Moved."))
    user.post("/ai/chat", json={"message": "yes, move it to the 9th"})
    assert user.get("/tasks/T-1").json()["deadline"] == "2026-10-09"
    assert len(user.get("/tasks").json()) == 1


def test_invalid_tool_arguments_are_rejected(user, fake_llm):
    fake_llm.push(call("create_task", title="x", priority="URGENT!!!", sql="drop table"),
                  lambda m: say(last_tool(m)["error"]))
    assert user.post("/ai/chat", json={"message": "hi"}).json()["reply"] == "invalid_arguments"
    assert user.get("/tasks").json() == []


def test_pro_morning_routine_plan_and_evening_review(user, fake_play, fake_llm):
    make_pro(user, fake_play)
    user.patch("/me", json={"planning_preferences": {"work_start": "08:30"}})
    user.post("/calendar/sync", json={"window_start": "2026-10-01T00:00:00+05:30", "window_end": "2026-10-02T00:00:00+05:30",
                                      "events": [{"event_id": "m1", "title": "Partner meeting",
                                                  "start": "2026-10-01T11:00:00+05:30", "end": "2026-10-01T12:00:00+05:30"}]})
    fc = user.post("/tasks", json={"title": "Forecasting model", "estimate_minutes": 360}).json()["ref"]
    cda = user.post("/tasks", json={"title": "CDA review", "estimate_minutes": 150}).json()["ref"]
    opener = user.post("/ai/morning-plan").json()["reply"]
    assert "1 meeting today" in opener and opener.endswith("What would you like to accomplish today?")
    fake_llm.push(call("propose_daily_plan", selections=[{"task": fc, "minutes": 120}, {"task": cda}]),
                  lambda m: say("Plan: " + ", ".join(f"{b['task_ref']} {b['start'][11:16]}-{b['end'][11:16]}"
                                                    for b in last_tool(m)["result"]["blocks"]) + ". Does that work?"))
    r = user.post("/ai/chat", json={"message": "Do 2 hours of forecasting and finish the CDA."}).json()
    assert "T-1 08:30-10:30" in r["reply"] and r["workflow"]["phase"] == "plan_proposed"
    assert fake_llm.calls[-1]["model"] == "gpt-4.1"  # Pro routine -> capable model
    assert user.get("/today").json()["time_blocks"] == []  # nothing saved before confirmation
    fake_llm.push(call("confirm_daily_plan"), say("Saved."))
    user.post("/ai/chat", json={"message": "Yes."})
    assert len(user.get("/today").json()["time_blocks"]) == 2

    clock.freeze(ist(2026, 10, 1, 19))
    assert "Evening review" in user.post("/ai/evening-review").json()["reply"]
    fake_llm.push(call("record_evening_review", entries=[
        {"task": fc, "outcome": "partial", "percent_complete": 35, "effort_minutes": 120},
        {"task": cda, "outcome": "partial", "percent_complete": 50, "blocker": "meeting ran long"}]),
        say("Recorded. Move the rest of the CDA to tomorrow morning?"))
    user.post("/ai/chat", json={"message": "Forecasting went fine, CDA halfway because the meeting ran long."})
    assert user.get(f"/tasks/{cda}").json()["percent_complete"] == 50
    fake_llm.push(call("apply_reschedule", tasks=[cda], new_date="2026-10-02"), say("Moved."))
    r = user.post("/ai/chat", json={"message": "yes"}).json()
    assert r["workflow"]["mode"] == "idle"
    assert user.get(f"/tasks/{cda}").json()["planned_date"] == "2026-10-02"


def test_free_user_gates(user, fake_llm):
    r = user.post("/ai/morning-plan")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "pro_required"
    user.post("/calendar/sync", json={"window_start": "2026-10-01T00:00:00+05:30", "window_end": "2026-10-02T00:00:00+05:30",
                                      "events": [{"event_id": "m1", "title": "Board", "start": "2026-10-01T11:00:00+05:30",
                                                  "end": "2026-10-01T12:00:00+05:30"}]})
    fake_llm.push(call("get_meeting_context", meeting="M-1"), lambda m: say(last_tool(m)["error"]))
    assert user.post("/ai/chat", json={"message": "brief me"}).json()["reply"] == "pro_required"


def test_usage_limits_and_reset(user, fake_llm):
    cap = user.get("/usage").json()["ai_messages"]["day"]["limit"]
    for _ in range(cap):
        fake_llm.push(say("ok"))
        assert user.post("/ai/chat", json={"message": "hi"}).status_code == 200
    r = user.post("/ai/chat", json={"message": "hi"})
    assert r.status_code == 429 and r.json()["detail"]["code"] == "ai_limit_reached"
    clock.freeze(ist(2026, 10, 2, 9))  # user's local midnight passed -> daily quota resets
    fake_llm.push(say("ok"))
    assert user.post("/ai/chat", json={"message": "hi"}).status_code == 200
    with SessionLocal() as db:
        rows = db.scalars(select(AIRequest)).all()
        assert len(rows) == cap + 1 and all(r.cost_micro_usd > 0 for r in rows)


def test_llm_outage_refunds_and_idempotent_chat(user, fake_llm):
    fake_llm.fail = True
    r = user.post("/ai/chat", json={"message": "hi"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "ai_unavailable"
    assert user.get("/usage").json()["ai_messages"]["day"]["used"] == 0
    fake_llm.fail = False
    fake_llm.push(call("create_task", title="Call the bank"), say("Added."))
    h = {"Idempotency-Key": "chat-1"}
    r1 = user.post("/ai/chat", json={"message": "remind me to call the bank"}, headers=h)
    r2 = user.post("/ai/chat", json={"message": "remind me to call the bank"}, headers=h)
    assert r1.json() == r2.json() and r2.headers.get("Idempotent-Replay") == "true"
    assert len(user.get("/tasks").json()) == 1 and len(fake_llm.calls) == 3  # 1 failed + 2 for the first send


def test_preferences_changed_conversationally(user, fake_llm):
    fake_llm.push(call("update_preference", key="evening_time", value="20:30"), say("Done."))
    user.post("/ai/chat", json={"message": "do my evening review at 8:30pm"})
    assert user.get("/me").json()["evening_time"] == "20:30"


def test_transcript_hides_tool_messages(user, fake_llm):
    fake_llm.push(call("search_tasks", query="x"), say("Nothing found."))
    user.post("/ai/chat", json={"message": "anything about x?"})
    msgs = user.get("/ai/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"] and msgs[1]["content"] == "Nothing found."
