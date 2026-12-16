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


def test_appointments_show_my_bookings_with_details(web):
    week = web.get("/api/appointments", params={"from": "2026-11-30", "to": "2026-12-07"}).json()
    assert week["mine"] == [{
        "id": week["mine"][0]["id"], "vehicle": "2020 Toyota Camry", "services": ["Wheel alignment"],
        "start_at": "2026-12-04T10:00:00", "end_at": "2026-12-04T11:00:00",
        "status": "confirmed", "total_cents": 12000,
    }]


def test_other_customers_are_merged_busy_times_with_no_details(web):
    r = web.get("/api/appointments", params={"from": "2026-11-30", "to": "2026-12-07"})
    # Three overlapping morning bookings (Tom, Sam, Dee) become one range; James stays separate.
    assert r.json()["busy"] == [
        {"start_at": "2026-12-03T09:00:00", "end_at": "2026-12-03T11:00:00"},
        {"start_at": "2026-12-03T13:00:00", "end_at": "2026-12-03T16:00:00"},
    ]
    for leak in ("James Chen", "Tom Reilly", "Honda Civic", "37000", "Brake pads"):
        assert leak not in r.text


def test_other_customers_cancelled_bookings_are_not_busy(web):
    conn = connection.connect()
    conn.execute("UPDATE appointments SET status = 'cancelled' WHERE start_at = '2026-12-03T13:00:00'")
    conn.commit()
    conn.close()
    busy = web.get("/api/appointments", params={"from": "2026-11-30", "to": "2026-12-07"}).json()["busy"]
    assert busy == [{"start_at": "2026-12-03T09:00:00", "end_at": "2026-12-03T11:00:00"}]


def test_appointment_range_excludes_the_end_day(web):
    thursday = web.get("/api/appointments", params={"from": "2026-12-03", "to": "2026-12-04"}).json()
    assert thursday["mine"] == []  # Maria's booking is Friday
    assert len(thursday["busy"]) == 2


def test_merge_joins_overlapping_and_touching_ranges():
    assert api._merge([("T10", "T11"), ("T09", "T10"), ("T13", "T14"), ("T09", "T09:30")]) == [
        {"start_at": "T09", "end_at": "T11"}, {"start_at": "T13", "end_at": "T14"},
    ]
