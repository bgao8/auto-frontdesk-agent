"""list_my_bookings (#6). Same seed and frozen clock as test_booking.py:

Clock: Tuesday 2026-12-01 10:00. Maria's only booking is the Fri Dec 4 10:00-11:00 alignment.
Priya has none.
"""
import pytest

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.tools.cancel_booking import cancel_booking
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import create_booking
from frontdesk.tools.errors import ToolInputError
from frontdesk.tools.get_quote import get_quote
from frontdesk.tools.list_my_bookings import list_my_bookings
from frontdesk.tools.registry import TOOLS

FROZEN_NOW = "2026-12-01T10:00"


@pytest.fixture
def conn(tmp_path):
    with clock.frozen(FROZEN_NOW):
        db = connection.connect(tmp_path / "test.db")
        connection.init_schema(db)
        seed.seed(db)
        yield db
    db.close()


def customer(conn, name):
    row = conn.execute("SELECT id FROM customers WHERE name = ?", (name,)).fetchone()
    return ToolContext(shop_id=seed.SHOP_ID, customer_id=row["id"])


def listed(conn, ctx):
    return list_my_bookings(conn, ctx, {})["bookings"]


def test_lists_only_my_bookings_with_details(conn):
    r = list_my_bookings(conn, customer(conn, "Maria Lopez"), {})
    assert len(r["bookings"]) == 1
    b = r["bookings"][0]
    assert (b["drop_off"], b["status"], b["total_cents"]) == ("2026-12-04T10:00:00", "confirmed", 12000)
    assert b["vehicle"] == "2020 Toyota Camry"
    assert [s["code"] for s in b["services"]] == ["wheel_alignment"]
    assert "next_step" not in r


def test_no_bookings_is_an_answer_not_an_error(conn):
    r = list_my_bookings(conn, customer(conn, "Priya Shah"), {})
    assert r["bookings"] == []
    assert "no upcoming bookings" in r["next_step"]


def test_other_shops_are_excluded(conn):
    maria = customer(conn, "Maria Lopez")
    assert listed(conn, ToolContext(shop_id=maria.shop_id + 1, customer_id=maria.customer_id)) == []


def test_soonest_first(conn):
    # Booked after the seeded Friday job, but happens before it.
    maria = customer(conn, "Maria Lopez")
    vehicle_id = conn.execute("SELECT id FROM vehicles WHERE customer_id = ?", (maria.customer_id,)).fetchone()["id"]
    q = get_quote(conn, maria, {"vehicle_id": vehicle_id, "service_codes": ["oil_change"]})
    create_booking(conn, maria, {"quote_id": q["quote_id"], "drop_off": "2026-12-02T08:00:00"})
    assert [b["drop_off"] for b in listed(conn, maria)] == ["2026-12-02T08:00:00", "2026-12-04T10:00:00"]


@pytest.mark.parametrize("status, shown", [
    ("pending", True), ("confirmed", True), ("cancelled", False), ("completed", False),
])
def test_only_active_bookings(conn, status, shown):
    maria = customer(conn, "Maria Lopez")
    conn.execute("UPDATE appointments SET status = ? WHERE customer_id = ?", (status, maria.customer_id))
    assert len(listed(conn, maria)) == int(shown)


@pytest.mark.parametrize("now, shown", [("2026-12-04T10:30", True), ("2026-12-04T11:01", False)])
def test_job_in_progress_is_listed_and_a_past_one_is_not(conn, now, shown):
    with clock.frozen(now):
        assert len(listed(conn, customer(conn, "Maria Lopez"))) == int(shown)


def test_ended_today_is_reported_separately(conn):
    # The bug this covers: a booking that ended mid-conversation vanished, and the agent called it lost.
    maria = customer(conn, "Maria Lopez")
    assert list_my_bookings(conn, maria, {})["ended_today"] == []
    with clock.frozen("2026-12-04T12:51"):
        r = list_my_bookings(conn, maria, {})
    assert r["bookings"] == []
    assert [b["drop_off"] for b in r["ended_today"]] == ["2026-12-04T10:00:00"]
    assert r["ended_today"][0]["booked_at"] == "10:00 AM on Tuesday, Dec 1"
    assert "12:51 PM" in r["note"]


def test_ended_today_leaves_out_older_and_cancelled_bookings(conn):
    maria = customer(conn, "Maria Lopez")
    with clock.frozen("2026-12-05T09:00"):
        assert list_my_bookings(conn, maria, {})["ended_today"] == []
    conn.execute("UPDATE appointments SET status = 'cancelled' WHERE customer_id = ?", (maria.customer_id,))
    with clock.frozen("2026-12-04T12:51"):
        assert list_my_bookings(conn, maria, {})["ended_today"] == []


def test_listed_id_can_be_cancelled(conn):
    maria = customer(conn, "Maria Lopez")
    cancel_booking(conn, maria, {"booking_id": listed(conn, maria)[0]["booking_id"]})
    assert listed(conn, maria) == []


@pytest.mark.parametrize("args", [{"user_id": 2}, {"customer_id": 2}, {"status": "cancelled"}])
def test_takes_no_arguments(conn, args):
    with pytest.raises(ToolInputError):
        list_my_bookings(conn, customer(conn, "Maria Lopez"), args)


def test_registered_as_a_read_only_tool():
    assert TOOLS["list_my_bookings"].side_effects is False
