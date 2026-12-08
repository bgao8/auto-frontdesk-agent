"""Seed data for Main Street Auto (fictional).

Existing appointments are placed relative to clock.now(), so the shop always
has a busy "next Thursday" no matter when you seed. Freeze the clock
(FRONTDESK_NOW) to get identical data every time.

This writes rows directly and does NOT go through the booking tools or their
guardrails. It is test data, not an example of how booking should work.
"""

import sqlite3
from datetime import datetime, time, timedelta

from frontdesk import clock, config
from frontdesk.db.connection import transaction

SHOP_ID = 1

HOURS = {  # weekday (0 = Mon) -> (opens, closes). Sunday missing = closed.
    0: ("08:00", "18:00"),
    1: ("08:00", "18:00"),
    2: ("08:00", "18:00"),
    3: ("08:00", "18:00"),
    4: ("08:00", "18:00"),
    5: ("09:00", "14:00"),
}

RESOURCES = [  # code, name, capacity
    ("lift", "Lift", 3),
    ("alignment_rack", "Alignment rack", 1),
    ("mechanic", "Mechanic", 3),
]

# code, name, labor $, minutes, part_type, parts_billed, resources needed besides a mechanic
SERVICES = [
    ("oil_change", "Oil change", 70, 45, "oil_filter", False, ["lift"]),
    ("brake_pads_front", "Brake pads, front axle", 200, 120, "brake_pads_front", True, ["lift"]),
    ("brake_pads_rear", "Brake pads, rear axle", 200, 120, "brake_pads_rear", True, ["lift"]),
    ("tire_rotation", "Tire rotation", 40, 30, None, False, ["lift"]),
    ("wheel_alignment", "Wheel alignment", 120, 60, None, False, ["alignment_rack"]),
    ("diagnostic", "Diagnostic", 110, 60, None, False, ["lift"]),
    ("battery_replacement", "Battery replacement", 60, 30, "battery", True, []),
    ("state_inspection", "State inspection", 50, 45, None, False, ["lift"]),
]

# Run order within one booking (low first). Gaps of 10 leave room to slot in new services.
# Diagnose first (it may change the rest of the job); alignment after anything that touches
# brakes, wheels, or tires; inspection last, on the finished car.
SEQUENCE = {
    "diagnostic": 10,
    "battery_replacement": 20,
    "oil_change": 30,
    "brake_pads_front": 40,
    "brake_pads_rear": 50,
    "tire_rotation": 60,
    "wheel_alignment": 70,
    "state_inspection": 80,
}

DESCRIPTIONS = {
    "oil_change": "Oil and filter change. Filter included in the price.",
    "brake_pads_front": "Replace front brake pads. Labor price; pads billed separately.",
    "brake_pads_rear": "Replace rear brake pads. Labor price; pads billed separately.",
    "diagnostic": "Inspect and diagnose a problem: warning lights, noises, leaks, drivability. Repairs quoted separately.",
    "battery_replacement": "Test and replace battery. Labor price; battery billed separately.",
    "state_inspection": "NY state safety/emissions inspection. Pass or fail is determined by the inspection.",
}

# sku, part_type, name, price $, qty on hand, lead days, (make, model, year_from, year_to)
PARTS = [
    ("OF-TOY-01", "oil_filter", "Oil filter (Toyota)", 8, 12, 2, ("Toyota", "Camry", 2018, 2023)),
    ("OF-HON-01", "oil_filter", "Oil filter (Honda)", 7, 10, 2, ("Honda", "Civic", 2016, 2021)),
    ("OF-FRD-01", "oil_filter", "Oil filter (Ford)", 9, 0, 2, ("Ford", "F-150", 2015, 2020)),
    ("BP-F-TOY", "brake_pads_front", "Front brake pads (Camry)", 65, 4, 3, ("Toyota", "Camry", 2018, 2023)),
    ("BP-R-TOY", "brake_pads_rear", "Rear brake pads (Camry)", 55, 0, 3, ("Toyota", "Camry", 2018, 2023)),
    ("BP-F-HON", "brake_pads_front", "Front brake pads (Civic)", 60, 3, 3, ("Honda", "Civic", 2016, 2021)),
    ("BP-R-HON", "brake_pads_rear", "Rear brake pads (Civic)", 50, 2, 3, ("Honda", "Civic", 2016, 2021)),
    ("BP-F-FRD", "brake_pads_front", "Front brake pads (F-150)", 95, 2, 3, ("Ford", "F-150", 2015, 2020)),
    ("BP-R-FRD", "brake_pads_rear", "Rear brake pads (F-150)", 85, 1, 3, ("Ford", "F-150", 2015, 2020)),
    ("BAT-H6", "battery", "Battery group H6 (Camry)", 165, 3, 2, ("Toyota", "Camry", 2018, 2023)),
    ("BAT-H5", "battery", "Battery group H5 (Civic)", 150, 0, 2, ("Honda", "Civic", 2016, 2021)),
    ("BAT-H7", "battery", "Battery group H7 (F-150)", 190, 2, 2, ("Ford", "F-150", 2015, 2020)),
]

# name, phone, email, notes, vehicles [(year, make, model)]
CUSTOMERS = [
    ("Maria Lopez", "+1-555-0101", "maria@example.com", None, [(2020, "Toyota", "Camry")]),
    ("James Chen", "+1-555-0102", "james@example.com", None, [(2018, "Honda", "Civic")]),
    ("Tom Reilly", "+1-555-0103", None, "Customer since 2015.", [(2017, "Ford", "F-150")]),
    ("Priya Shah", "+1-555-0104", "priya@example.com", "New customer, no vehicle on file.", []),
    ("Sam Ortiz", "+1-555-0105", None, None, [(2016, "Honda", "Accord")]),
    ("Dee Park", "+1-555-0106", None, None, [(2019, "Subaru", "Outback")]),
]


def _next_weekday(after: datetime, weekday: int) -> datetime:
    """The next date strictly after `after` that falls on `weekday` (0 = Mon), at midnight."""
    days = (weekday - after.weekday() - 1) % 7 + 1
    return datetime.combine((after + timedelta(days=days)).date(), time(0), tzinfo=after.tzinfo)


def seed(conn: sqlite3.Connection) -> None:
    now = clock.now()
    ts = clock.to_db(now)

    with transaction(conn):
        conn.execute(
            "INSERT INTO shops (id, name, timezone, deposit_threshold_cents, deposit_percent) VALUES (?, ?, ?, ?, ?)",
            (SHOP_ID, "Main Street Auto", config.SHOP_TIMEZONE, 500_00, 25),
        )
        conn.executemany(
            "INSERT INTO shop_hours (shop_id, weekday, opens, closes) VALUES (?, ?, ?, ?)",
            [(SHOP_ID, day, opens, closes) for day, (opens, closes) in HOURS.items()],
        )

        resource_ids = {}
        for code, name, capacity in RESOURCES:
            cur = conn.execute(
                "INSERT INTO resource_types (shop_id, code, name, capacity) VALUES (?, ?, ?, ?)",
                (SHOP_ID, code, name, capacity),
            )
            resource_ids[code] = cur.lastrowid

        services = {}
        for code, name, labor, minutes, part_type, billed, needs in SERVICES:
            cur = conn.execute(
                """INSERT INTO services (shop_id, code, name, labor_cents, duration_min, sequence, part_type,
                                        parts_billed, description)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (SHOP_ID, code, name, labor * 100, minutes, SEQUENCE[code], part_type, int(billed),
                 DESCRIPTIONS.get(code)),
            )
            services[code] = {"id": cur.lastrowid, "labor": labor * 100, "minutes": minutes, "billed": billed,
                              "sequence": SEQUENCE[code]}
            for resource in ["mechanic", *needs]:
                conn.execute(
                    "INSERT INTO service_resources (service_id, resource_type_id, quantity) VALUES (?, ?, 1)",
                    (cur.lastrowid, resource_ids[resource]),
                )

        parts = {}
        for sku, part_type, name, price, qty, lead, (make, model, y_from, y_to) in PARTS:
            cur = conn.execute(
                """INSERT INTO parts (shop_id, part_type, sku, name, price_cents, qty_on_hand, order_lead_days)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (SHOP_ID, part_type, sku, name, price * 100, qty, lead),
            )
            parts[sku] = {"id": cur.lastrowid, "price": price * 100}
            conn.execute(
                "INSERT INTO part_fitments (part_id, make, model, year_from, year_to) VALUES (?, ?, ?, ?, ?)",
                (cur.lastrowid, make, model, y_from, y_to),
            )

        customers, vehicles = {}, {}
        for name, phone, email, notes, cars in CUSTOMERS:
            cur = conn.execute(
                "INSERT INTO customers (shop_id, name, phone, email, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (SHOP_ID, name, phone, email, notes, ts),
            )
            customers[name] = cur.lastrowid
            for year, make, model in cars:
                v = conn.execute(
                    "INSERT INTO vehicles (customer_id, year, make, model) VALUES (?, ?, ?, ?)",
                    (cur.lastrowid, year, make, model),
                )
                vehicles[name] = v.lastrowid

        def book(customer: str, start: datetime, items: list[tuple[str, str | None]], status: str) -> None:
            """items = [(service_code, part_sku or None)]; services run back to back, in sequence order."""
            lines, t = [], start
            for code, sku in sorted(items, key=lambda item: services[item[0]]["sequence"]):
                svc = services[code]
                part_cents = parts[sku]["price"] if sku and svc["billed"] else 0
                end = t + timedelta(minutes=svc["minutes"])
                lines.append((svc["id"], parts[sku]["id"] if sku else None, svc["labor"], part_cents,
                              clock.to_db(t), clock.to_db(end)))
                t = end
            subtotal = sum(line[2] + line[3] for line in lines)
            cur = conn.execute(
                """INSERT INTO appointments (shop_id, customer_id, vehicle_id, start_at, end_at, status,
                                             subtotal_cents, total_cents, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (SHOP_ID, customers[customer], vehicles.get(customer), clock.to_db(start),
                 clock.to_db(t), status, subtotal, subtotal, ts, ts),
            )
            conn.executemany(
                """INSERT INTO appointment_items (appointment_id, service_id, part_id, labor_cents, part_cents,
                                                  start_at, end_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [(cur.lastrowid, *line) for line in lines],
            )

        thursday = _next_weekday(now, 3)
        friday = thursday + timedelta(days=1)

        # Thursday 9:00-9:45: all 3 lifts and all 3 mechanics are busy.
        book("Tom Reilly", thursday.replace(hour=9), [("brake_pads_front", "BP-F-FRD")], "confirmed")
        book("Sam Ortiz", thursday.replace(hour=9), [("diagnostic", None)], "confirmed")
        book("Dee Park", thursday.replace(hour=9), [("state_inspection", None)], "confirmed")
        # Thursday afternoon: a multi-service booking to reschedule / trim in scenarios.
        book("James Chen", thursday.replace(hour=13),
             [("brake_pads_front", "BP-F-HON"), ("diagnostic", None)], "confirmed")
        # Friday 10:00-11:00: the only alignment rack is taken.
        book("Maria Lopez", friday.replace(hour=10), [("wheel_alignment", None)], "confirmed")


def summary(conn: sqlite3.Connection) -> dict[str, int]:
    tables = [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
