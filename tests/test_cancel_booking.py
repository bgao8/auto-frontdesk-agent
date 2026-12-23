"""cancel_booking (#6). Same seed and frozen clock as test_booking.py:

Clock: Tuesday 2026-12-01 10:00. Maria's only booking is the Fri Dec 4 10:00-11:00 alignment,
which takes the only alignment rack. James has a booking on Thu Dec 3 at 13:00.
"""
import pytest

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.tools.cancel_booking import cancel_booking
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.find_open_slots import find_open_slots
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
    """The customer's context and the id of their seeded booking."""
    row = conn.execute(
        "SELECT c.id AS cid, a.id AS aid FROM customers c JOIN appointments a ON a.customer_id = c.id WHERE c.name = ?",
        (name,),
    ).fetchone()
    return ToolContext(shop_id=seed.SHOP_ID, customer_id=row["cid"]), row["aid"]


def booking(conn, booking_id):
    return dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (booking_id,)).fetchone())


def set_status(conn, booking_id, status):
    conn.execute("UPDATE appointments SET status = ? WHERE id = ?", (status, booking_id))


def friday_alignment_times(conn, ctx):
    vehicle_id = conn.execute("SELECT id FROM vehicles WHERE customer_id = ?", (ctx.customer_id,)).fetchone()["id"]
    r = find_open_slots(conn, ctx, {"vehicle_id": vehicle_id, "service_codes": ["wheel_alignment"],
                                    "preferred_date": "2026-12-04"})
    return [o["drop_off"] for o in r["options"]]


# ----------------------------------------------------------------- happy path


@pytest.mark.parametrize("status", ["confirmed", "pending"])
def test_cancels_an_active_booking(conn, status):
    ctx, bid = customer(conn, "Maria Lopez")
    set_status(conn, bid, status)

    with clock.frozen("2026-12-01T11:00"):
        r = cancel_booking(conn, ctx, {"booking_id": bid})

    assert (r["booking_id"], r["status"]) == (bid, "cancelled")
    row = booking(conn, bid)
    assert row["status"] == "cancelled"
    assert row["updated_at"] == "2026-12-01T11:00:00"


def test_cancelling_frees_the_slot(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    assert "2026-12-04T10:00:00" not in friday_alignment_times(conn, ctx)
    cancel_booking(conn, ctx, {"booking_id": bid})
    assert "2026-12-04T10:00:00" in friday_alignment_times(conn, ctx)


def test_cancelling_keeps_the_rows_for_history(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    r = cancel_booking(conn, ctx, {"booking_id": bid})
    assert [s["code"] for s in r["services"]] == ["wheel_alignment"]


def test_only_the_requested_booking_changes(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    cancel_booking(conn, ctx, {"booking_id": bid})
    cancelled = conn.execute("SELECT id FROM appointments WHERE status = 'cancelled'").fetchall()
    assert [r["id"] for r in cancelled] == [bid]


# ---------------------------------------------------------------- idempotency


def test_cancelling_twice_changes_nothing(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    cancel_booking(conn, ctx, {"booking_id": bid})
    before = booking(conn, bid)

    # Inside the 2-hour cutoff, so this also checks that a late retry isn't rejected.
    with clock.frozen("2026-12-04T09:00"):
        r = cancel_booking(conn, ctx, {"booking_id": bid})

    assert r["status"] == "cancelled"
    assert "already cancelled" in r["next_step"]
    assert booking(conn, bid) == before


# ------------------------------------------------------------------ ownership


def test_cannot_cancel_someone_elses_booking(conn):
    maria, _ = customer(conn, "Maria Lopez")
    _, james_booking = customer(conn, "James Chen")
    before = booking(conn, james_booking)

    with pytest.raises(ToolRejected) as not_yours:
        cancel_booking(conn, maria, {"booking_id": james_booking})
    with pytest.raises(ToolRejected) as missing:
        cancel_booking(conn, maria, {"booking_id": 9999})

    assert booking(conn, james_booking) == before
    # Same wording for both, so the model can't probe which ids exist.
    assert str(not_yours.value).replace(str(james_booking), "N") == str(missing.value).replace("9999", "N")


def test_cannot_cancel_a_booking_at_another_shop(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    other_shop = ToolContext(shop_id=ctx.shop_id + 1, customer_id=ctx.customer_id)
    with pytest.raises(ToolRejected):
        cancel_booking(conn, other_shop, {"booking_id": bid})
    assert booking(conn, bid)["status"] == "confirmed"


# ------------------------------------------------------------- business rules


def test_cannot_cancel_a_completed_job(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    set_status(conn, bid, "completed")
    with pytest.raises(ToolRejected, match="completed"):
        cancel_booking(conn, ctx, {"booking_id": bid})
    assert booking(conn, bid)["status"] == "completed"


def test_exactly_two_hours_before_is_allowed(conn):
    ctx, bid = customer(conn, "Maria Lopez")
    with clock.frozen("2026-12-04T08:00"):
        assert cancel_booking(conn, ctx, {"booking_id": bid})["status"] == "cancelled"


@pytest.mark.parametrize("now", ["2026-12-04T08:01", "2026-12-04T10:30", "2026-12-05T09:00"])
def test_too_late_to_cancel(conn, now):
    # One minute inside the cutoff, during the job, and the day after.
    ctx, bid = customer(conn, "Maria Lopez")
    with clock.frozen(now), pytest.raises(ToolRejected, match="2 hours"):
        cancel_booking(conn, ctx, {"booking_id": bid})
    assert booking(conn, bid)["status"] == "confirmed"


# ------------------------------------------------------------------ arguments


@pytest.mark.parametrize("args", [
    {},
    {"booking_id": None},
    {"booking_id": "5"},
    {"booking_id": True},
    {"booking_id": 5, "customer_id": 2},  # identity never comes from the model
])
def test_bad_arguments(conn, args):
    ctx, _ = customer(conn, "Maria Lopez")
    with pytest.raises(ToolInputError):
        cancel_booking(conn, ctx, args)


def test_registered_as_a_side_effect_tool():
    assert TOOLS["cancel_booking"].side_effects is True
