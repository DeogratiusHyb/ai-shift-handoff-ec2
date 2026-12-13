"""End-to-end tests of the required workflow, with vLLM replaced by a stub.

Run:  DB_PATH=/tmp/test_handoff.db python -m pytest -q
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from fastapi.testclient import TestClient  # noqa: E402

import app as app_module  # noqa: E402
import db  # noqa: E402


async def fake_vllm(shift_name, raw_notes):
    return {
        "id": "chatcmpl-test",
        "model": "Qwen/Qwen2.5-0.5B-Instruct",
        "choices": [{"message": {"content": f"1) Completed Tasks\n- {raw_notes}\n2) Issues / Alerts\n- None reported\n3) Action Items for Next Shift\n- None reported"}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 30},
    }


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(app_module, "call_vllm", fake_vllm)
    if os.path.exists(os.environ["DB_PATH"]):
        os.remove(os.environ["DB_PATH"])
    db.init_db()
    with db.get_conn() as conn:
        conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('admin', ?, 'admin')",
                     (db.hash_password("adminpass1"),))


def client():
    return TestClient(app_module.app)


def login(c, u, p):
    return c.post("/api/login", json={"username": u, "password": p})


def test_full_verification_flow():
    admin = client()
    assert login(admin, "admin", "adminpass1").status_code == 200
    r = admin.post("/api/admin/users", json={"username": "cashier1", "password": "cashierpass"})
    assert r.status_code == 201
    uid = r.json()["id"]

    user = client()  # separate browser session
    assert login(user, "cashier1", "cashierpass").json()["role"] == "user"
    gen = user.post("/api/handoff", json={"shift_name": "Overnight", "raw_notes": "Counted register"}).json()
    assert "Completed Tasks" in gen["summary"]
    rid = user.post("/api/reports", json={"shift_name": "Overnight", "raw_notes": "Counted register",
                                          "summary": gen["summary"], "model": gen["model"]}).json()["id"]

    # Log out: new input now requires login.
    user.post("/api/logout")
    assert user.post("/api/handoff", json={"shift_name": "x", "raw_notes": "y"}).status_code == 401
    assert user.get(f"/api/reports/{rid}").status_code == 401

    # "Restart": a brand-new app client against the same database file.
    user = client()
    login(user, "cashier1", "cashierpass")
    assert user.get(f"/api/reports/{rid}").json()["summary"] == gen["summary"]

    # Regular user cannot create or delete accounts.
    assert user.post("/api/admin/users", json={"username": "sneaky", "password": "sneakypass"}).status_code == 403
    assert user.delete(f"/api/admin/users/{uid}").status_code == 403
    with db.get_conn() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE username='sneaky'").fetchone() is None

    # Admin deletes the user: existing session and fresh login both fail.
    assert admin.delete(f"/api/admin/users/{uid}").status_code == 200
    assert user.get(f"/api/reports/{rid}").status_code == 401
    assert login(client(), "cashier1", "cashierpass").status_code == 401


def test_ownership_is_checked():
    admin = client()
    login(admin, "admin", "adminpass1")
    for n in ("alice", "bobby"):
        admin.post("/api/admin/users", json={"username": n, "password": "password123"})
    a, b = client(), client()
    login(a, "alice", "password123")
    login(b, "bobby", "password123")
    rid = a.post("/api/reports", json={"shift_name": "s", "raw_notes": "n", "summary": "secret"}).json()["id"]
    assert b.get(f"/api/reports/{rid}").status_code == 404
    assert b.get("/api/reports").json() == []


def test_unauthenticated_requests_are_rejected():
    c = client()
    assert c.post("/api/handoff", json={"shift_name": "x", "raw_notes": "y"}).status_code == 401
    assert c.get("/api/reports").status_code == 401
    assert c.post("/api/admin/users", json={"username": "x", "password": "y"}).status_code == 401
    assert login(c, "admin", "wrong").status_code == 401
