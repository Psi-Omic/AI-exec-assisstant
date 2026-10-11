from sqlalchemy import select

from app.database.session import SessionLocal
from app.models import AuditEvent, Task
from tests.conftest import make_pro


def test_task_crud_with_subtasks(user):
    r = user.post("/tasks", json={"title": "Finish the export model", "deadline": "2026-10-02", "estimate_minutes": 240,
                                  "subtasks": ["data cleaning", "modelling", "validation"]})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["ref"] == "T-1" and [s["title"] for s in t["subtasks"]] == ["data cleaning", "modelling", "validation"]
    s = t["subtasks"][0]
    assert user.patch(f"/subtasks/{s['id']}", json={"status": "Completed"}).json()["completed_at"]
    assert user.get(f"/tasks/{t['id']}").json()["subtask_progress"] == "1/3"
    upd = user.patch(f"/tasks/{t['ref']}", json={"percent_complete": 40}).json()
    assert upd["status"] == "In Progress"  # lifecycle consistency
    done = user.patch(f"/tasks/{t['id']}", json={"status": "Completed"}).json()
    assert done["percent_complete"] == 100
    assert user.get("/tasks").json() == []  # open only by default
    assert len(user.get("/tasks", params={"include_closed": True}).json()) == 1
    assert user.delete(f"/tasks/{t['id']}").status_code == 204
    assert user.get(f"/tasks/{t['id']}").status_code == 404


def test_idempotent_create(user):
    body = {"title": "Pay vendor invoice"}
    r1 = user.post("/tasks", json=body, headers={"Idempotency-Key": "k-123"})
    r2 = user.post("/tasks", json=body, headers={"Idempotency-Key": "k-123"})
    assert r1.status_code == r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"] and r2.headers.get("Idempotent-Replay") == "true"
    assert len(user.get("/tasks").json()) == 1
    assert user.post("/tasks", json={"title": "Other"}, headers={"Idempotency-Key": "k-123"}).status_code == 422


def test_duplicate_detection(user):
    user.post("/tasks", json={"title": "Finish the CDA review"})
    r = user.post("/tasks", json={"title": "finish CDA review"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "possible_duplicate"
    assert r.json()["detail"]["existing"][0]["ref"] == "T-1"
    assert user.post("/tasks", json={"title": "finish CDA review", "force": True}).status_code == 201


def test_free_limits_and_pro_raises_them(user, fake_play):
    lim = user.get("/features").json()["limits"]["active_projects"]
    for i in range(lim):
        assert user.post("/projects", json={"name": f"Project {i}"}).status_code == 201
    r = user.post("/projects", json={"name": "One too many"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "limit_reached"
    make_pro(user, fake_play)
    assert user.post("/projects", json={"name": "One too many"}).status_code == 201


def test_writes_are_audited(user):
    t = user.post("/tasks", json={"title": "Audit me"}).json()
    user.patch(f"/tasks/{t['id']}", json={"priority": "High"})
    with SessionLocal() as db:
        task = db.scalar(select(Task))
        events = db.scalars(select(AuditEvent).where(AuditEvent.entity_id == str(task.id))
                            .order_by(AuditEvent.created_at)).all()
        assert [e.action for e in events] == ["create", "update"]
        assert events[1].after == {"priority": "High"} and events[1].actor == "user"
        assert events[0].request_id


def test_validation_errors(user):
    assert user.post("/tasks", json={"title": ""}).status_code == 422
    assert user.post("/tasks", json={"title": "x", "priority": "Urgent!!"}).status_code == 422
    assert user.post("/tasks", json={"title": "x", "evil": 1}).status_code == 422
    assert user.patch("/tasks/T-999", json={"title": "x"}).status_code == 404
    assert user.get("/tasks/not-a-uuid").status_code == 404


def test_method_override_for_android_clients(user):
    t = user.post("/tasks", json={"title": "Override me"}).json()
    r = user.post(f"/tasks/{t['id']}", json={"priority": "High"}, headers={"X-HTTP-Method-Override": "PATCH"})
    assert r.status_code == 200 and r.json()["priority"] == "High"
