from datetime import timedelta

from app.services import clock
from tests.conftest import U


def test_register_login_me(client, user):
    assert user.get("/me").json()["email"] == "ani@example.com"
    r = client.post("/auth/login", json={"email": "ANI@example.com", "password": user.password})
    assert r.status_code == 200 and r.json()["access_token"]
    assert client.post("/auth/register", json={"email": "ani@example.com", "password": "x" * 12}).status_code == 409


def test_bad_credentials_are_generic(client, user):
    r1 = client.post("/auth/login", json={"email": "ani@example.com", "password": "wrong password!"})
    r2 = client.post("/auth/login", json={"email": "nobody@example.com", "password": "wrong password!"})
    assert r1.status_code == r2.status_code == 401
    assert r1.json() == r2.json()


def test_requires_auth(client):
    for path in ("/me", "/tasks", "/today", "/subscription", "/features", "/usage"):
        assert client.get(path).status_code == 401
    assert client.get("/tasks", headers={"Authorization": "Bearer forged.token.value"}).status_code == 401


def test_access_token_expires_and_refresh_rotates(client, user):
    clock.advance(minutes=16)
    assert client.get("/me", headers=user.h).status_code == 401
    r = client.post("/auth/refresh", json={"refresh_token": user.refresh})
    assert r.status_code == 200
    new = r.json()
    assert user.client.get("/me", headers={"Authorization": f"Bearer {new['access_token']}"}).status_code == 200
    # reusing the old (rotated) refresh token revokes the whole family - including the new token
    assert client.post("/auth/refresh", json={"refresh_token": user.refresh}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": new["refresh_token"]}).status_code == 401


def test_logout_revokes(client, user):
    assert client.post("/auth/logout", json={"refresh_token": user.refresh}).status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": user.refresh}).status_code == 401


def test_login_rate_limited(client, user):
    codes = [client.post("/auth/login", json={"email": "ani@example.com", "password": "bad password!"}).status_code
             for _ in range(12)]
    assert 429 in codes


def test_users_cannot_touch_each_others_data(client, user, other):
    t = user.post("/tasks", json={"title": "Private task", "subtasks": ["a"]}).json()
    p = user.post("/projects", json={"name": "Secret project"}).json()
    sub_id = t["subtasks"][0]["id"]
    for path in (f"/tasks/{t['id']}", f"/tasks/{t['ref']}"):
        assert other.get(path).status_code == 404
        assert other.patch(path, json={"title": "pwned"}).status_code == 404
        assert other.delete(path).status_code == 404
    assert other.patch(f"/subtasks/{sub_id}", json={"status": "Completed"}).status_code == 404
    assert other.patch(f"/projects/{p['id']}", json={"name": "x"}).status_code == 404
    assert other.post(f"/tasks/{t['id']}/subtasks", json={"title": "x"}).status_code == 404
    assert other.get("/tasks").json() == []
    # other user's task id cannot be referenced as a project/dependency either
    assert other.post("/tasks", json={"title": "Mine", "project_id": p["id"]}).status_code == 404
    assert user.get(f"/tasks/{t['id']}").json()["title"] == "Private task"


def test_expired_session_after_long_time(client, user):
    clock.advance(days=61)
    assert client.post("/auth/refresh", json={"refresh_token": user.refresh}).status_code == 401
    _ = timedelta
