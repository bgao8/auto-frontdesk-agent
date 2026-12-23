"""modify_booking (#6). Same seed and frozen clock as test_booking.py:

Clock: Tuesday 2026-12-01 10:00. Thu Dec 3 9:00-9:45 all lifts and mechanics are busy.
James: Thu Dec 3 13:00-16:00, diagnostic ($110) then front pads ($260).
Maria: Fri Dec 4 10:00-11:00, alignment ($120), which takes the only rack.
"""
import pytest

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import create_booking
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.find_open_slots import find_open_slots
from frontdesk.tools.get_quote import get_quote
from frontdesk.tools.modify_booking import modify_booking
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
    """The customer's context, vehicle id, and seeded booking id."""
    row = conn.execute(
        """SELECT c.id AS cid, v.id AS vid, a.id AS aid FROM customers c
           JOIN vehicles v ON v.customer_id = c.id JOIN appointments a ON a.customer_id = c.id
           WHERE c.name = ?""", (name,)).fetchone()
    return ToolContext(shop_id=seed.SHOP_ID, customer_id=row["cid"]), row["vid"], row["aid"]


def quote(conn, ctx, vid, codes):
    return get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": codes})["quote_id"]


def snapshot(conn, booking_id):
    """The booking and its items, to prove a rejected change left them alone."""
    a = conn.execute("SELECT * FROM appointments WHERE id = ?", (booking_id,)).fetchone()
    items = conn.execute("SELECT * FROM appointment_items WHERE appointment_id = ? ORDER BY id", (booking_id,)).fetchall()
    return tuple(a), [tuple(i) for i in items]


def codes(result):
    return [s["code"] for s in result["services"]]


def assert_rejected(conn, ctx, booking_id, args, match):
    before = snapshot(conn, booking_id)
    with pytest.raises(ToolRejected, match=match):
        modify_booking(conn, ctx, {"booking_id": booking_id, **args})
    assert snapshot(conn, booking_id) == before


# ------------------------------------------------------------------ the changes


def test_time_only_move_keeps_price_and_services(conn):
    ctx, _, bid = customer(conn, "James Chen")
    r = modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-08T09:00:00"})
    assert (r["booking_id"], r["drop_off"], r["pickup"]) == (bid, "2026-12-08T09:00:00", "2026-12-08T12:00:00")
    assert (r["status"], r["total_cents"]) == ("confirmed", 37000)
    assert codes(r) == ["diagnostic", "brake_pads_front"]


def test_move_keeps_the_agreed_price_even_if_the_menu_changed(conn):
    ctx, _, bid = customer(conn, "Maria Lopez")
    conn.execute("UPDATE services SET labor_cents = 99900 WHERE code = 'wheel_alignment'")
    r = modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-08T09:00:00"})
    assert r["total_cents"] == 12000


def test_move_and_skip_the_diagnostic(conn):
    ctx, vid, bid = customer(conn, "James Chen")
    q = quote(conn, ctx, vid, ["brake_pads_front"])
    r = modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-08T09:00:00", "quote_id": q})
    assert (r["drop_off"], r["pickup"]) == ("2026-12-08T09:00:00", "2026-12-08T11:00:00")
    assert (codes(r), r["total_cents"]) == (["brake_pads_front"], 26000)
    assert conn.execute("SELECT quote_id FROM appointments WHERE id = ?", (bid,)).fetchone()[0] == q


def test_service_change_keeps_the_time(conn):
    ctx, vid, bid = customer(conn, "James Chen")
    r = modify_booking(conn, ctx, {"booking_id": bid, "quote_id": quote(conn, ctx, vid, ["diagnostic"])})
    assert (r["drop_off"], codes(r)) == ("2026-12-03T13:00:00", ["diagnostic"])


def test_deposit_and_status_follow_the_new_total(conn):
    # Front + rear pads + diagnostic on the Civic = 260 + 250 + 110 = $620 -> 25% = $155.
    ctx, vid, bid = customer(conn, "James Chen")
    big = quote(conn, ctx, vid, ["diagnostic", "brake_pads_front", "brake_pads_rear"])
    r = modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-08T09:00:00", "quote_id": big})
    assert (r["status"], r["total_cents"], r["deposit_required_cents"]) == ("pending", 62000, 15500)
    assert "deposit" in r["next_step"]

    # A time-only move doesn't confirm it without the deposit.
    r = modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-09T09:00:00"})
    assert (r["status"], r["deposit_required_cents"]) == ("pending", 15500)

    r = modify_booking(conn, ctx, {"booking_id": bid, "quote_id": quote(conn, ctx, vid, ["diagnostic"])})
    assert (r["status"], r["deposit_required_cents"]) == ("confirmed", 0)


# -------------------------------------------------------------------- capacity


def test_a_booking_does_not_block_itself(conn):
    ctx, vid, bid = customer(conn, "Maria Lopez")
    search = {"vehicle_id": vid, "service_codes": ["wheel_alignment"], "preferred_date": "2026-12-04"}

    def offered(args):
        with clock.frozen("2026-12-04T07:30"):  # so 10:00 and 10:30 are among the first options
            return [o["drop_off"] for o in find_open_slots(conn, ctx, args)["options"]]

    assert "2026-12-04T10:30:00" not in offered(search)
    assert "2026-12-04T10:30:00" in offered({**search, "booking_id": bid})
    r = modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-04T10:30:00"})
    assert r["pickup"] == "2026-12-04T11:30:00"


def test_moving_frees_the_old_slot_and_holds_the_new_one(conn):
    ctx, vid, bid = customer(conn, "Maria Lopez")
    modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-08T09:00:00"})
    sam, sams_car, _ = customer(conn, "Sam Ortiz")
    with pytest.raises(ToolRejected):
        create_booking(conn, sam, {"quote_id": quote(conn, sam, sams_car, ["wheel_alignment"]), "drop_off": "2026-12-08T09:00:00"})
    create_booking(conn, sam, {"quote_id": quote(conn, sam, sams_car, ["wheel_alignment"]), "drop_off": "2026-12-04T10:00:00"})


def test_cannot_move_into_a_full_time(conn):
    ctx, _, bid = customer(conn, "James Chen")
    assert_rejected(conn, ctx, bid, {"drop_off": "2026-12-03T09:00:00"}, "original booking still stands")


def test_new_services_must_fit_before_closing(conn):
    ctx, vid, bid = customer(conn, "James Chen")
    q = quote(conn, ctx, vid, ["diagnostic", "brake_pads_front", "brake_pads_rear"])  # 5 h
    assert_rejected(conn, ctx, bid, {"drop_off": "2026-12-08T14:00:00", "quote_id": q}, "doesn't fit")


@pytest.mark.parametrize("drop_off, match", [
    ("2026-12-01T11:00:00", "too soon"),
    ("2026-12-06T10:00:00", "isn't open"),   # Sunday
    ("2026-12-08T09:15:00", "half hour"),
    ("2027-01-15T09:00:00", "30 days"),
])
def test_new_time_follows_the_booking_rules(conn, drop_off, match):
    ctx, _, bid = customer(conn, "Maria Lopez")
    assert_rejected(conn, ctx, bid, {"drop_off": drop_off}, match)


# -------------------------------------------------------------- parts on order


@pytest.fixture
def rear_pads(conn):
    """Maria's Camry rear pads: none in stock, 3-day order, booked for Fri Dec 4 13:00 with a diagnostic."""
    ctx, vid, _ = customer(conn, "Maria Lopez")
    q = quote(conn, ctx, vid, ["diagnostic", "brake_pads_rear"])
    return ctx, vid, create_booking(conn, ctx, {"quote_id": q, "drop_off": "2026-12-04T13:00:00"})["booking_id"]


def test_ordered_parts_do_not_restart_the_wait(conn, rear_pads):
    # On Thursday the pads are already due Friday, so later on Friday is fine.
    ctx, vid, bid = rear_pads
    with clock.frozen("2026-12-03T10:00"):
        slots = find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["diagnostic", "brake_pads_rear"], "booking_id": bid})
        assert slots["options"][0]["drop_off"].startswith("2026-12-04")
        modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-04T14:00:00"})
        r = modify_booking(conn, ctx, {"booking_id": bid, "quote_id": quote(conn, ctx, vid, ["brake_pads_rear"])})
    assert (r["drop_off"], codes(r)) == ("2026-12-04T14:00:00", ["brake_pads_rear"])


def test_cannot_move_before_the_parts_arrive(conn, rear_pads):
    ctx, _, bid = rear_pads
    assert_rejected(conn, ctx, bid, {"drop_off": "2026-12-03T13:00:00"}, "ordered")


def test_added_parts_on_order_push_the_day_out(conn):
    ctx, vid, bid = customer(conn, "Maria Lopez")
    with clock.frozen("2026-12-03T10:00"):  # pads ordered Thursday arrive Sunday, after Friday's booking
        q = quote(conn, ctx, vid, ["wheel_alignment", "brake_pads_rear"])
        assert_rejected(conn, ctx, bid, {"quote_id": q}, "ordered")


# ------------------------------------------------------------------ ownership


def test_cannot_touch_someone_elses_booking(conn):
    maria, vid, _ = customer(conn, "Maria Lopez")
    _, _, james_booking = customer(conn, "James Chen")
    assert_rejected(conn, maria, james_booking, {"drop_off": "2026-12-08T09:00:00"}, "No booking")
    with pytest.raises(ToolRejected, match="No booking"):
        find_open_slots(conn, maria, {"vehicle_id": vid, "service_codes": ["diagnostic"], "booking_id": james_booking})


def test_quote_must_be_mine_for_this_car_and_unused(conn):
    ctx, vid, bid = customer(conn, "Maria Lopez")
    james, james_car, _ = customer(conn, "James Chen")
    assert_rejected(conn, ctx, bid, {"quote_id": quote(conn, james, james_car, ["diagnostic"])}, "No quote")

    second_car = conn.execute("INSERT INTO vehicles (customer_id, year, make, model) VALUES (?, 2018, 'Honda', 'Civic')",
                              (ctx.customer_id,)).lastrowid
    assert_rejected(conn, ctx, bid, {"quote_id": quote(conn, ctx, second_car, ["diagnostic"])}, "different vehicle")

    used = quote(conn, ctx, vid, ["diagnostic"])
    create_booking(conn, ctx, {"quote_id": used, "drop_off": "2026-12-08T09:00:00"})
    assert_rejected(conn, ctx, bid, {"quote_id": used}, "already used")


# -------------------------------------------------------------- quotes, status


def test_stale_quotes_are_refused(conn):
    ctx, vid, bid = customer(conn, "Maria Lopez")
    q = quote(conn, ctx, vid, ["diagnostic"])
    conn.execute("UPDATE services SET labor_cents = 12000 WHERE code = 'diagnostic'")
    assert_rejected(conn, ctx, bid, {"quote_id": q}, "Prices changed")
    conn.execute("UPDATE quotes SET expires_at = '2026-11-30T00:00:00' WHERE id = ?", (q,))
    assert_rejected(conn, ctx, bid, {"quote_id": q}, "expired")


@pytest.mark.parametrize("status", ["cancelled", "completed"])
def test_inactive_bookings_cannot_change(conn, status):
    ctx, _, bid = customer(conn, "Maria Lopez")
    conn.execute("UPDATE appointments SET status = ? WHERE id = ?", (status, bid))
    assert_rejected(conn, ctx, bid, {"drop_off": "2026-12-08T09:00:00"}, status)


def test_two_hour_cutoff(conn):
    ctx, _, bid = customer(conn, "Maria Lopez")  # Friday 10:00
    with clock.frozen("2026-12-04T08:01"):
        assert_rejected(conn, ctx, bid, {"drop_off": "2026-12-08T09:00:00"}, "2 hours")
    with clock.frozen("2026-12-04T08:00"):
        modify_booking(conn, ctx, {"booking_id": bid, "drop_off": "2026-12-08T09:00:00"})


def test_repeating_a_change_is_safe(conn):
    ctx, vid, bid = customer(conn, "James Chen")
    args = {"booking_id": bid, "drop_off": "2026-12-08T09:00:00", "quote_id": quote(conn, ctx, vid, ["diagnostic"])}
    modify_booking(conn, ctx, args)
    before = snapshot(conn, bid)
    r = modify_booking(conn, ctx, args)
    assert "nothing changed" in r["next_step"]
    assert snapshot(conn, bid) == before


# ------------------------------------------------------------------ arguments


@pytest.mark.parametrize("args", [
    {"drop_off": "2026-12-08T09:00:00"},
    {"booking_id": 5},
    {"booking_id": "5", "drop_off": "2026-12-08T09:00:00"},
    {"booking_id": 5, "drop_off": "Tuesday morning"},
    {"booking_id": 5, "drop_off": None},
    {"booking_id": 5, "quote_id": True},
    {"booking_id": 5, "quote_id": 1, "price": 0},
])
def test_bad_arguments(conn, args):
    ctx, _, _ = customer(conn, "Maria Lopez")
    with pytest.raises(ToolInputError):
        modify_booking(conn, ctx, args)


def test_registered_as_a_side_effect_tool():
    assert TOOLS["modify_booking"].side_effects is True
