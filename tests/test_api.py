"""HTTP API. The agent turn is faked here: no model calls. Clock: Tuesday 2026-12-01 10:00."""
import pytest
from fastapi.testclient import TestClient

from frontdesk import api, clock, config
from frontdesk.agent.loop import TurnResult
from frontdesk.db import connection, seed


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    api.app.dependency_overrides[api.get_client] = lambda: None
    with clock.frozen("2026-12-01T10:00"):
        conn = connection.connect()
        connection.init_schema(conn)
        seed.seed(conn)
        conn.close()
        yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def fake_turn(monkeypatch, status="done", text="Hi!"):
    calls = []

    def run_turn(conn, client, conversation_id, customer_text, client_message_id):
        calls.append((conversation_id, customer_text, client_message_id))
        return TurnResult(7, status, text, 1, 10, 5)

    monkeypatch.setattr(api, "run_turn", run_turn)
    return calls


def test_profile_shows_only_the_demo_customers_vehicles(web):
    me = web.get("/api/me").json()
    assert me["name"] == "Maria Lopez"
    assert [(v["year"], v["make"], v["model"], v["trim"]) for v in me["vehicles"]] == [(2020, "Toyota", "Camry", "Base")]


def test_profile_with_no_vehicle_on_file(web, monkeypatch):
    monkeypatch.setattr(api, "DEMO_PHONE", "+1-555-0104")
    assert web.get("/api/me").json() == {"name": "Priya Shah", "vehicles": []}


def test_message_runs_a_turn_and_returns_the_reply(web, monkeypatch):
    calls = fake_turn(monkeypatch)
    cid = web.post("/api/conversations").json()["id"]
    r = web.post(f"/api/conversations/{cid}/messages", json={"message_id": "m1", "text": "hello"})
    assert r.status_code == 200
    assert r.json() == {"turn_id": 7, "status": "done", "reply": "Hi!"}
    assert calls == [(cid, "hello", "m1")]


def test_resend_while_still_running_is_409(web, monkeypatch):
    fake_turn(monkeypatch, status="running", text=None)
    cid = web.post("/api/conversations").json()["id"]
    r = web.post(f"/api/conversations/{cid}/messages", json={"message_id": "m1", "text": "hello"})
    assert r.status_code == 409


def test_cannot_post_to_another_customers_conversation(web, monkeypatch):
    calls = fake_turn(monkeypatch)
    conn = connection.connect()
    other = conn.execute("SELECT id FROM customers WHERE name = 'Tom Reilly'").fetchone()["id"]
    cid = conn.execute(
        "INSERT INTO conversations (shop_id, customer_id, channel, created_at) VALUES (1, ?, 'web', '2026-12-01T10:00:00')",
        (other,),
    ).lastrowid
    conn.close()
    r = web.post(f"/api/conversations/{cid}/messages", json={"message_id": "m1", "text": "hello"})
    assert r.status_code == 404
    assert calls == []


def test_empty_message_is_rejected(web):
    cid = web.post("/api/conversations").json()["id"]
    r = web.post(f"/api/conversations/{cid}/messages", json={"message_id": "m1", "text": ""})
    assert r.status_code == 422


def test_appointments_for_a_week(web):
    rows = web.get("/api/appointments", params={"from": "2026-11-30", "to": "2026-12-07"}).json()
    assert len(rows) == 5
    james = next(r for r in rows if r["customer"] == "James Chen")
    assert james == {
        "id": james["id"], "customer": "James Chen", "vehicle": "2018 Honda Civic",
        "services": ["Diagnostic", "Brake pads, front axle"],
        "start_at": "2026-12-03T13:00:00", "end_at": "2026-12-03T16:00:00",
        "status": "confirmed", "total_cents": 37000,
    }


def test_appointment_range_excludes_the_end_day(web):
    thursday = web.get("/api/appointments", params={"from": "2026-12-03", "to": "2026-12-04"}).json()
    assert len(thursday) == 4
