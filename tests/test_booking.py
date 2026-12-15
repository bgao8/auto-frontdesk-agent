"""create_booking (#6). Same seed and frozen clock as test_scheduling.py:

Clock: Tuesday 2026-12-01 10:00. Thu Dec 3 9:00-9:45 all lifts and mechanics busy;
Fri Dec 4 10:00-11:00 the only alignment rack is taken. Hours Mon-Fri 8-18, Sat 9-14, Sun closed.
"""
import pytest

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import create_booking
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.find_open_slots import find_open_slots
from frontdesk.tools.get_quote import get_quote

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
    row = conn.execute(
        "SELECT c.id AS cid, v.id AS vid FROM customers c JOIN vehicles v ON v.customer_id = c.id WHERE c.name = ?",
        (name,),
    ).fetchone()
    return ToolContext(shop_id=seed.SHOP_ID, customer_id=row["cid"]), row["vid"]


def quote(conn, name, codes):
    ctx, vid = customer(conn, name)
    return ctx, get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": codes})["quote_id"]


def appointments(conn, quote_id):
    return conn.execute("SELECT * FROM appointments WHERE quote_id = ?", (quote_id,)).fetchall()


# ----------------------------------------------------------------- happy path


def test_books_the_first_offered_slot(conn):
    ctx, vid = customer(conn, "Maria Lopez")
    q = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"]})
    slot = find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"]})["options"][0]

    r = create_booking(conn, ctx, {"quote_id": q["quote_id"], "drop_off": slot["drop_off"]})

    assert r["status"] == "confirmed"
    assert (r["drop_off"], r["pickup"]) == (slot["drop_off"], slot["pickup"])
    assert r["total_cents"] == q["total_cents"] == 7000
    assert r["deposit_required_cents"] == 0
    items = conn.execute("SELECT * FROM appointment_items WHERE appointment_id = ?", (r["booking_id"],)).fetchall()
    assert len(items) == 1 and items[0]["start_at"] == slot["drop_off"]


def test_over_threshold_needs_deposit_and_stays_pending(conn):
    # F-150 front + rear pads = $580 -> 25% deposit = $145.
    ctx, q = quote(conn, "Tom Reilly", ["brake_pads_front", "brake_pads_rear"])
    r = create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T08:00:00"})
    assert r["status"] == "pending"
    assert (r["total_cents"], r["deposit_required_cents"]) == (58000, 14500)
    assert "deposit" in r["next_step"]


def test_services_get_their_own_blocks_in_sequence_order(conn):
    ctx, q = quote(conn, "Maria Lopez", ["wheel_alignment", "oil_change"])
    r = create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T08:00:00"})
    assert [s["code"] for s in r["services"]] == ["oil_change", "wheel_alignment"]
    assert r["services"][1]["start"] >= r["services"][0]["end"]


def test_same_quote_twice_returns_the_same_booking(conn):
    ctx, q = quote(conn, "Maria Lopez", ["oil_change"])
    first = create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T08:00:00"})
    again = create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T09:00:00"})
    assert again["booking_id"] == first["booking_id"]
    assert again["drop_off"] == "2026-12-02T08:00:00"
    assert "already booked" in again["next_step"]
    assert len(appointments(conn, q)) == 1


# ------------------------------------------------------------------- capacity


def test_full_slot_is_refused(conn):
    # Thursday 9:00: all 3 lifts busy.
    ctx, q = quote(conn, "Maria Lopez", ["oil_change"])
    with pytest.raises(ToolRejected, match="no longer available"):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-03T09:00:00"})
    assert appointments(conn, q) == []


def test_last_alignment_rack_goes_to_the_first_booking_only(conn):
    maria, q1 = quote(conn, "Maria Lopez", ["wheel_alignment"])
    james, q2 = quote(conn, "James Chen", ["wheel_alignment"])
    create_booking(conn, maria, {"quote_id": q1, "drop_off": "2026-12-04T11:00:00"})
    with pytest.raises(ToolRejected, match="no longer available"):
        create_booking(conn, james, {"quote_id": q2, "drop_off": "2026-12-04T11:00:00"})


# ---------------------------------------------------------------------- time


@pytest.mark.parametrize("drop_off, message", [
    ("2026-12-01T10:30:00", "too soon"),          # needs 2 hours' notice
    ("2026-11-30T09:00:00", "too soon"),          # in the past
    ("2026-12-02T08:15:00", "half hour"),         # off the grid
    ("2026-12-06T10:00:00", "isn't open"),        # Sunday
    ("2026-12-02T19:00:00", "isn't open"),        # after closing
    ("2027-01-15T10:00:00", "30 days"),
])
def test_bad_times_are_refused(conn, drop_off, message):
    ctx, q = quote(conn, "Maria Lopez", ["oil_change"])
    with pytest.raises(ToolRejected, match=message):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": drop_off})


def test_part_on_order_blocks_earlier_days(conn):
    # Camry rear pads: none in stock, 3-day lead time -> Friday at the earliest.
    ctx, q = quote(conn, "Maria Lopez", ["brake_pads_rear"])
    with pytest.raises(ToolRejected, match="ordered"):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T08:00:00"})
    assert create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-04T08:00:00"})["status"] == "confirmed"


def test_job_that_runs_past_closing_is_refused(conn):
    # Saturday closes at 14:00; front pads take 2 hours.
    ctx, q = quote(conn, "Maria Lopez", ["brake_pads_front"])
    with pytest.raises(ToolRejected, match="no longer available"):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-05T13:00:00"})


# --------------------------------------------------------------- the quote


def test_someone_elses_quote_is_refused(conn):
    _, toms_quote = quote(conn, "Tom Reilly", ["oil_change"])
    maria, _ = customer(conn, "Maria Lopez")
    with pytest.raises(ToolRejected, match="No quote"):
        create_booking(conn, maria, {"quote_id": toms_quote, "drop_off": "2026-12-02T08:00:00"})


def test_expired_quote_is_refused(conn):
    ctx, q = quote(conn, "Maria Lopez", ["oil_change"])
    with clock.frozen("2026-12-09T10:00"), pytest.raises(ToolRejected, match="expired"):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-10T08:00:00"})


def test_quote_with_unknown_part_price_is_refused(conn):
    # No front pads in the catalog for Sam Ortiz's Accord.
    ctx, q = quote(conn, "Sam Ortiz", ["brake_pads_front"])
    with pytest.raises(ToolRejected, match="no known price"):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T08:00:00"})


def test_price_change_since_quote_is_refused(conn):
    ctx, q = quote(conn, "Maria Lopez", ["oil_change"])
    conn.execute("UPDATE services SET labor_cents = labor_cents + 500 WHERE code = 'oil_change'")
    with pytest.raises(ToolRejected, match="Prices changed"):
        create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-02T08:00:00"})


# ------------------------------------------------------------------- input


@pytest.mark.parametrize("args", [
    {},
    {"quote_id": "1", "drop_off": "2026-12-02T08:00:00"},
    {"quote_id": True, "drop_off": "2026-12-02T08:00:00"},
    {"quote_id": 1},
    {"quote_id": 1, "drop_off": "Thursday morning"},
    {"quote_id": 1, "drop_off": "2026-12-02T08:00:00", "price_cents": 0},
])
def test_invalid_input(conn, args):
    ctx, _ = customer(conn, "Maria Lopez")
    with pytest.raises(ToolInputError):
        create_booking(conn, ctx, args)
