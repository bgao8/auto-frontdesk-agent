"""Scheduling (#5): shop hours, capacity, open slots.

Clock is frozen at Tuesday 2026-12-01 10:00. The seed then has:
  Thu Dec 3, 9:00-9:45  all 3 lifts and all 3 mechanics busy (lifts stay 1/3 busy until 11:00)
  Thu Dec 3, 13:00-16:00  James Chen: diagnostic, then front pads (1 lift)
  Fri Dec 4, 10:00-11:00  the only alignment rack is taken
Hours: Mon-Fri 8-18, Sat 9-14, Sun closed.
"""
from datetime import date, datetime, timedelta

import pytest

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.scheduling import (
    capacity,
    find_options,
    load_services,
    opening_hours,
    place,
)
from frontdesk.tools import find_open_slots as tool_module
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.find_open_slots import find_open_slots

FROZEN_NOW = "2026-12-01T10:00"  # a Tuesday
TUE, THU, FRI, SAT, SUN, MON = (date(2026, 12, d) for d in (1, 3, 4, 5, 6, 7))
SHOP = seed.SHOP_ID


@pytest.fixture
def conn(tmp_path):
    with clock.frozen(FROZEN_NOW):
        db = connection.connect(tmp_path / "test.db")
        connection.init_schema(db)
        seed.seed(db)
        yield db
    db.close()


def at(day: date, hhmm: str) -> datetime:
    """Shop-local, timezone-aware datetime, like the scheduler uses."""
    return clock.from_db(f"{day.isoformat()}T{hhmm}:00")


def drop_offs(options) -> list[datetime]:
    return [o.drop_off for o in options]


def resource_id(conn, code: str) -> int:
    return conn.execute(
        "SELECT id FROM resource_types WHERE shop_id = ? AND code = ?", (SHOP, code)
    ).fetchone()["id"]


def ctx_for(conn, name):
    row = conn.execute(
        "SELECT c.id AS cid, v.id AS vid FROM customers c JOIN vehicles v ON v.customer_id = c.id WHERE c.name = ?",
        (name,),
    ).fetchone()
    return ToolContext(shop_id=SHOP, customer_id=row["cid"]), row["vid"]


# ------------------------------------------------------------ capacity


def test_all_three_lifts_full_thursday_nine(conn):
    options = find_options(conn, SHOP, ["oil_change"], THU)
    # 8:30 would run into 9:00; 9:00 and 9:30 are full (the 9:00-9:45 jobs hold the 9:30 cell).
    assert drop_offs(options) == [at(THU, t) for t in ("08:00", "10:00", "10:30", "11:00", "11:30")]


def test_service_without_a_lift_still_fits_when_lifts_are_full(conn):
    # Mechanics are full at Thursday 9:00 too, so even a battery (mechanic only) can't go then.
    options = find_options(conn, SHOP, ["battery_replacement"], THU)
    assert at(THU, "09:00") not in drop_offs(options)
    assert at(THU, "08:00") in drop_offs(options)


def test_alignment_rack_taken_friday(conn):
    options = find_options(conn, SHOP, ["wheel_alignment"], FRI)
    # 9:30 would overlap the 10:00 booking; the rack is free again at 11:00.
    assert drop_offs(options) == [at(FRI, t) for t in ("08:00", "08:30", "09:00", "11:00", "11:30")]


def test_other_resources_overlap_freely(conn):
    # The rack is taken Fri 10-11, but an oil change only needs a lift and a mechanic.
    options = find_options(conn, SHOP, ["oil_change"], FRI, limit=10)
    assert at(FRI, "10:00") in drop_offs(options)


def test_pending_holds_capacity_cancelled_does_not(conn):
    maria = "SELECT id FROM appointments WHERE start_at LIKE '2026-12-04T10:%'"
    appt_id = conn.execute(maria).fetchone()["id"]

    conn.execute("UPDATE appointments SET status = 'pending' WHERE id = ?", (appt_id,))
    assert at(FRI, "10:00") not in drop_offs(find_options(conn, SHOP, ["wheel_alignment"], FRI, limit=10))

    conn.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appt_id,))
    assert at(FRI, "10:00") in drop_offs(find_options(conn, SHOP, ["wheel_alignment"], FRI, limit=10))


def test_times_are_timezone_aware(conn):
    # Regression: naive opening hours never matched the aware usage keys, so everything "fit".
    opens, closes = opening_hours(conn, SHOP, THU)
    assert opens.tzinfo is not None and closes.tzinfo is not None
    assert all(o.drop_off.tzinfo is not None for o in find_options(conn, SHOP, ["oil_change"], THU))


# --------------------------------------------------------------- hours


def test_two_hour_job_at_saturday_one_pm_rejected(conn):
    services = load_services(conn, SHOP, ["brake_pads_front"])
    cap = capacity(conn, SHOP)
    opens, closes = opening_hours(conn, SHOP, SAT)
    assert place(opens, closes, at(SAT, "13:00"), services, {}, cap) is None  # would end 15:00, closes 14:00
    assert place(opens, closes, at(SAT, "12:00"), services, {}, cap) is not None  # ends exactly at close


def test_saturday_options_all_finish_by_close(conn):
    options = find_options(conn, SHOP, ["brake_pads_front"], SAT, limit=50)
    saturday = [o for o in options if o.drop_off.date() == SAT]
    assert saturday[0].drop_off == at(SAT, "09:00")
    assert saturday[-1].drop_off == at(SAT, "12:00")
    assert all(o.pickup <= at(SAT, "14:00") for o in saturday)


def test_closed_sunday_rolls_to_monday(conn):
    assert opening_hours(conn, SHOP, SUN) is None
    options = find_options(conn, SHOP, ["oil_change"], SUN)
    assert options[0].drop_off == at(MON, "08:00")


def test_two_hours_notice(conn):
    assert find_options(conn, SHOP, ["oil_change"], TUE)[0].drop_off == at(TUE, "12:00")
    with clock.frozen("2026-12-01T10:10"):
        # 12:10 rounds up to the next grid time.
        assert find_options(conn, SHOP, ["oil_change"], TUE)[0].drop_off == at(TUE, "12:30")


def test_past_preferred_date_means_earliest(conn):
    options = find_options(conn, SHOP, ["oil_change"], date(2026, 11, 1))
    assert options[0].drop_off == at(TUE, "12:00")


def test_nothing_after_thirty_days(conn):
    options = find_options(conn, SHOP, ["oil_change"], date(2026, 12, 31), limit=100)
    assert options and all(o.drop_off.date() <= date(2026, 12, 31) for o in options)


# ---------------------------------------------------- multi-service visits


def test_services_run_in_sequence_order(conn):
    # Asked in the "wrong" order; diagnostic (10) still goes before the oil change (30).
    option = find_options(conn, SHOP, ["oil_change", "diagnostic"], MON)[0]
    ids = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM services")}
    assert [b.service_id for b in option.time_blocks] == [ids["diagnostic"], ids["oil_change"]]
    assert option.time_blocks[0].end <= option.time_blocks[1].start


def test_next_service_starts_on_the_next_grid_time(conn):
    # Oil change 8:00-8:45, so the alignment starts at 9:00, not 8:45.
    option = find_options(conn, SHOP, ["oil_change", "wheel_alignment"], MON)[0]
    assert [(b.start, b.end) for b in option.time_blocks] == [
        (at(MON, "08:00"), at(MON, "08:45")),
        (at(MON, "09:00"), at(MON, "10:00")),
    ]


def test_tie_on_pickup_keeps_the_later_drop_off(conn):
    # 8:30, 9:00, 9:30 and 10:00 drop-offs all wait for the rack and finish at 12:00; keep 10:00.
    options = find_options(conn, SHOP, ["oil_change", "wheel_alignment"], FRI)
    assert [(o.drop_off, o.pickup) for o in options[:2]] == [
        (at(FRI, "08:00"), at(FRI, "10:00")),
        (at(FRI, "10:00"), at(FRI, "12:00")),
    ]


@pytest.mark.parametrize("rack_busy_until, fits", [("10:30", True), ("11:00", False)])
def test_max_two_hour_gap_between_services(conn, rack_busy_until, fits):
    # Oil change ends 8:45. Rack free at 10:30 -> 1h45 gap, OK. Free at 11:00 -> 2h15, too long.
    services = load_services(conn, SHOP, ["oil_change", "wheel_alignment"])
    cap = capacity(conn, SHOP)
    opens, closes = opening_hours(conn, SHOP, MON)
    rack = resource_id(conn, "alignment_rack")
    usage, cell = {}, at(MON, "08:00")
    while cell < at(MON, rack_busy_until):
        usage[(rack, cell)] = 1
        cell += timedelta(minutes=30)
    option = place(opens, closes, at(MON, "08:00"), services, usage, cap)
    assert (option is not None) == fits


@pytest.mark.parametrize("codes, message", [
    (["oil_change", "oil_change"], "duplicate"),
    (["brakes"], "unknown service"),
])
def test_bad_service_codes_raise(conn, codes, message):
    with pytest.raises(ValueError, match=message):
        find_options(conn, SHOP, codes, MON)


# ------------------------------------------------------------------- tool


def test_tool_returns_formatted_options(conn):
    ctx, vid = ctx_for(conn, "Maria Lopez")
    result = find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"]})
    assert result["vehicle"] == "2020 Toyota Camry"
    assert result["parts_wait_days"] == 0
    assert "next_step" not in result
    assert result["options"][0] == {
        "drop_off": "2026-12-01T12:00:00",
        "pickup": "2026-12-01T12:45:00",
        "day": "Tuesday, Dec 1",
        "drop_off_time": "12:00 PM",
        "pickup_time": "12:45 PM",
    }


def test_tool_part_on_order_pushes_the_first_day(conn):
    # Camry rear pads: 0 in stock, 3-day lead time -> nothing before Friday.
    ctx, vid = ctx_for(conn, "Maria Lopez")
    result = find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["brake_pads_rear"]})
    assert result["parts_wait_days"] == 3
    assert result["options"][0]["drop_off"].startswith("2026-12-04")
    assert "ordered" in result["next_step"]


def test_tool_preferred_date(conn):
    ctx, vid = ctx_for(conn, "Maria Lopez")
    result = find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"],
                                         "preferred_date": "2026-12-07"})
    assert result["options"][0]["drop_off"] == "2026-12-07T08:00:00"


def test_tool_rejects_date_past_booking_window(conn):
    ctx, vid = ctx_for(conn, "Maria Lopez")
    with pytest.raises(ToolRejected, match="30 days"):
        find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"],
                                    "preferred_date": "2027-01-01"})


def test_tool_no_options_tells_agent_what_to_do(conn, monkeypatch):
    monkeypatch.setattr(tool_module, "find_options", lambda *a, **k: [])
    ctx, vid = ctx_for(conn, "Maria Lopez")
    result = find_open_slots(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"]})
    assert result["options"] == []
    assert "separate days" in result["next_step"]


def test_tool_rejects_someone_elses_vehicle(conn):
    maria, _ = ctx_for(conn, "Maria Lopez")
    _, toms_vehicle = ctx_for(conn, "Tom Reilly")
    with pytest.raises(ToolRejected):
        find_open_slots(conn, maria, {"vehicle_id": toms_vehicle, "service_codes": ["oil_change"]})


@pytest.mark.parametrize("args", [
    {"service_codes": ["oil_change"]},                                    # no vehicle_id
    {"vehicle_id": True, "service_codes": ["oil_change"]},                # bool is not an id
    {"vehicle_id": 1},                                                    # no service_codes
    {"vehicle_id": 1, "service_codes": []},
    {"vehicle_id": 1, "service_codes": "oil_change"},                     # not a list
    {"vehicle_id": 1, "service_codes": ["brakes"]},
    {"vehicle_id": 1, "service_codes": ["oil_change", "oil_change"]},
    {"vehicle_id": 1, "service_codes": ["oil_change"], "preferred_date": "next week"},
    {"vehicle_id": 1, "service_codes": ["oil_change"], "preferred_date": 20261207},
    {"vehicle_id": 1, "service_codes": ["oil_change"], "shop_id": 2},     # shop comes from ctx
])
def test_tool_invalid_input(conn, args):
    ctx, _ = ctx_for(conn, "Maria Lopez")
    with pytest.raises(ToolInputError):
        find_open_slots(conn, ctx, args)
