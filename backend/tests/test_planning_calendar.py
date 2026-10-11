from datetime import datetime, timedelta, timezone

from app.services import clock
from tests.conftest import IST, U, ist, make_pro


def sync(u, events, day="2026-10-01"):
    r = u.post("/calendar/sync", json={"window_start": f"{day}T00:00:00+05:30", "window_end": "2026-10-15T00:00:00+05:30",
                                      "events": events})
    assert r.status_code == 200, r.text


def ev(eid, title, start, end, **kw):
    return {"event_id": eid, "title": title, "start": start, "end": end, **kw}


def test_calendar_sync_timezone_and_today(user):
    # device sends UTC; the user sees IST
    sync(user, [ev("e1", "Partner meeting", "2026-10-01T05:30:00Z", "2026-10-01T06:30:00Z", attendees=["p@x.com"])])
    today = user.get("/today").json()
    assert today["calendar"]["events"][0]["start"].startswith("2026-10-01T11:00:00+05:30")
    assert today["counts"]["meetings"] == 1
    # re-sync is authoritative: the event was deleted on the phone
    sync(user, [])
    assert user.get("/today").json()["counts"]["meetings"] == 0


def test_plan_avoids_meetings_and_confirm_persists(user):
    user.patch("/me", json={"planning_preferences": {"work_start": "08:30"}})
    sync(user, [ev("e1", "Partner meeting", "2026-10-01T11:00:00+05:30", "2026-10-01T12:00:00+05:30")])
    fc = user.post("/tasks", json={"title": "Forecasting model", "estimate_minutes": 360, "deadline": "2026-10-04"}).json()
    cda = user.post("/tasks", json={"title": "CDA review", "estimate_minutes": 150}).json()
    plan = user.post("/today/plan", json={"selections": [{"task": fc["ref"], "minutes": 120, "target": "baseline fitted"},
                                                         {"task": cda["ref"]}]}).json()
    blocks = plan["blocks"]
    meeting = (ist(2026, 10, 1, 11), ist(2026, 10, 1, 12))
    for b in blocks:
        s, e = datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])
        assert e <= meeting[0] or s >= meeting[1]
    assert (blocks[0]["task_ref"], blocks[0]["start"][11:16], blocks[0]["end"][11:16]) == ("T-1", "08:30", "10:30")
    assert blocks[1]["start"][11:16] == "13:45"  # after lunch, one contiguous block
    assert plan["capacity_minutes"] < plan["free_minutes"]  # interruption buffer
    r = user.post("/today/plan/confirm", json={"date": "2026-10-01", "blocks": blocks}, headers={"Idempotency-Key": "p1"})
    assert r.json()["blocks_created"] == 2
    user.post("/today/plan/confirm", json={"date": "2026-10-01", "blocks": blocks}, headers={"Idempotency-Key": "p1"})
    today = user.get("/today").json()
    assert len(today["time_blocks"]) == 2  # idempotent replay did not duplicate
    assert user.get(f"/tasks/{fc['id']}").json()["status"] == "Planned"
    # a block overlapping the meeting is refused
    bad = [{"task_id": cda["id"], "start": "2026-10-01T11:15:00+05:30", "end": "2026-10-01T11:45:00+05:30", "minutes": 30}]
    assert user.post("/today/plan/confirm", json={"date": "2026-10-01", "blocks": bad}).json()["conflicts"]


def test_evening_review_and_reschedule_keep_deadline(user):
    t = user.post("/tasks", json={"title": "CDA review", "estimate_minutes": 240, "deadline": "2026-10-05"}).json()
    plan = user.post("/today/plan", json={"selections": [{"task": t["ref"], "minutes": 120}]}).json()
    user.post("/today/plan/confirm", json={"date": "2026-10-01", "blocks": plan["blocks"]})
    clock.freeze(ist(2026, 10, 1, 19))
    r = user.post("/daily-review", json={"entries": [{"task": t["ref"], "outcome": "partial", "percent_complete": 50,
                                                      "effort_minutes": 100, "blocker": "meeting ran long",
                                                      "next_action": "finish sections 4-6"}]}).json()
    item = r["reschedule_proposal"]["items"][0]
    assert item["suggested_date"] == "2026-10-02" and item["remaining_minutes_estimate"] == 120
    task = user.get(f"/tasks/{t['id']}").json()
    assert (task["status"], task["percent_complete"], task["actual_minutes"], task["blocker"]) == \
        ("In Progress", 50, 100, "meeting ran long")
    log = user.get("/today").json()["daily_log"][0]
    assert log["effort_minutes"] == 100 and log["planned_target"].startswith("2h00")
    user.post("/daily-review/reschedule", json={"tasks": [t["ref"]], "new_date": "2026-10-02", "from_date": "2026-10-01"})
    task = user.get(f"/tasks/{t['id']}").json()
    assert task["planned_date"] == "2026-10-02" and task["deadline"] == "2026-10-05"


def test_free_planning_limits_and_pro_features(user, fake_play):
    refs = [user.post("/tasks", json={"title": f"Task number {i}", "estimate_minutes": 30}).json()["ref"] for i in range(4)]
    r = user.post("/today/plan", json={"selections": [{"task": x} for x in refs]})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "limit_reached"
    assert user.get("/today").json()["conflicts"] is None
    assert user.get("/reviews/weekly").status_code == 403
    days = user.get("/calendar/events").json()["days_ahead_allowed"]
    make_pro(user, fake_play)
    assert user.post("/today/plan", json={"selections": [{"task": x} for x in refs]}).status_code == 200
    assert user.get("/reviews/weekly").status_code == 200
    assert user.get("/calendar/events").json()["days_ahead_allowed"] > days


def test_conflicts_for_pro(user, fake_play):
    make_pro(user, fake_play)
    sync(user, [ev("a", "Board call", "2026-10-01T10:00:00+05:30", "2026-10-01T11:00:00+05:30"),
                ev("b", "Dentist", "2026-10-01T10:30:00+05:30", "2026-10-01T11:30:00+05:30")])
    c = user.get("/today").json()["conflicts"]
    assert c and c[0]["a"] == "Board call"


def test_notifications_once_quiet_hours_and_briefs(client, user, fake_play):
    sync(user, [ev("m", "Export Forecasting review", "2026-10-01T11:00:00+05:30", "2026-10-01T12:00:00+05:30")])
    user.post("/tasks", json={"title": "Draft forecast", "deadline": "2026-10-02"})
    clock.freeze(ist(2026, 10, 1, 6, 30))  # quiet hours
    r = user.get("/notifications/pending").json()
    assert r["notifications"] == [] and r["next_check_at"].startswith("2026-10-01T08:00")  # next: morning check-in
    clock.freeze(ist(2026, 10, 1, 8, 5))
    kinds = sorted(n["kind"] for n in user.get("/notifications/pending").json()["notifications"])
    assert kinds == ["deadline", "morning"]
    assert user.get("/notifications/pending").json()["notifications"] == []  # never repeated / no nagging
    clock.freeze(ist(2026, 10, 1, 10, 41))
    n = user.get("/notifications/pending").json()["notifications"]
    assert [x["kind"] for x in n] == ["meeting"] and "Relevant active tasks" not in n[0]["body"]  # free: no brief
    other = U(client, "pro@example.com")
    make_pro(other, fake_play, token="tok-other-" + "y" * 20)
    other.post("/calendar/sync", json={"window_start": "2026-10-01T00:00:00+05:30", "window_end": "2026-10-02T00:00:00+05:30",
                                       "events": [ev("m2", "Budget sync", "2026-10-01T11:00:00+05:30", "2026-10-01T11:30:00+05:30")]})
    body = [x for x in other.get("/notifications/pending").json()["notifications"] if x["kind"] == "meeting"][0]["body"]
    assert "No related projects" in body  # grounded brief says so instead of inventing context
    _ = (timedelta, timezone, IST)
