import sqlite3

import pytest

from frontdesk import clock
from frontdesk.db import connection, seed

FROZEN_NOW = "2026-12-01T10:00"  # a Tuesday


@pytest.fixture
def conn(tmp_path):
    with clock.frozen(FROZEN_NOW):
        db = connection.connect(tmp_path / "test.db")
        connection.init_schema(db)
        seed.seed(db)
        yield db
    db.close()


def test_seed_is_consistent(conn):
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    counts = seed.summary(conn)
    assert counts["services"] == 8
    assert counts["appointments"] == 5
    assert counts["turns"] == 0


def test_closed_sunday(conn):
    days = {r["weekday"] for r in conn.execute("SELECT weekday FROM shop_hours")}
    assert 6 not in days


def test_seeded_appointments_land_on_next_thursday(conn):
    starts = {r["start_at"] for r in conn.execute("SELECT start_at FROM appointments")}
    assert "2026-12-03T09:00:00" in starts  # Thursday after the frozen Tuesday
    assert "2026-12-04T10:00:00" in starts  # Friday alignment


def test_f150_battery_in_stock(conn):
    row = conn.execute(
        """SELECT p.sku, p.qty_on_hand FROM parts p
           JOIN part_fitments f ON f.part_id = p.id
           WHERE p.part_type = 'battery' AND f.make = 'Ford' AND f.model = 'F-150'
             AND 2017 BETWEEN f.year_from AND f.year_to"""
    ).fetchone()
    assert row["sku"] == "BAT-H7" and row["qty_on_hand"] > 0


def _insert_appointment(conn, discount_cents, escalation_id=None):
    ts = clock.to_db(clock.now())
    conn.execute(
        """INSERT INTO appointments (shop_id, customer_id, start_at, end_at, status, subtotal_cents,
                                     discount_cents, discount_escalation_id, total_cents, created_at, updated_at)
           VALUES (1, 1, '2026-12-07T08:00:00', '2026-12-07T09:00:00', 'pending', 10000, ?, ?, ?, ?, ?)""",
        (discount_cents, escalation_id, 10000 - discount_cents, ts, ts),
    )


def test_discount_without_approved_escalation_is_rejected(conn):
    with pytest.raises(sqlite3.IntegrityError, match="approved owner escalation"):
        _insert_appointment(conn, discount_cents=3000)

    ts = clock.to_db(clock.now())
    cur = conn.execute(
        "INSERT INTO escalations (shop_id, customer_id, kind, reason, created_at) VALUES (1, 1, 'discount', 'loyalty', ?)",
        (ts,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_appointment(conn, discount_cents=3000, escalation_id=cur.lastrowid)  # still 'open'

    conn.execute("UPDATE escalations SET status = 'approved' WHERE id = ?", (cur.lastrowid,))
    _insert_appointment(conn, discount_cents=3000, escalation_id=cur.lastrowid)


def test_total_must_match_subtotal_minus_discount(conn):
    ts = clock.to_db(clock.now())
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """INSERT INTO appointments (shop_id, customer_id, start_at, end_at, status, subtotal_cents,
                                         total_cents, created_at, updated_at)
               VALUES (1, 1, '2026-12-07T08:00:00', '2026-12-07T09:00:00', 'pending', 10000, 1, ?, ?)""",
            (ts, ts),
        )


def test_resent_message_cannot_create_second_turn(conn):
    ts = clock.to_db(clock.now())
    conn.execute("INSERT INTO conversations (shop_id, customer_id, created_at) VALUES (1, 1, ?)", (ts,))
    insert = "INSERT INTO turns (conversation_id, client_message_id, status, created_at) VALUES (1, 'msg-1', 'queued', ?)"
    conn.execute(insert, (ts,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, (ts,))


def test_transaction_rolls_back_on_error(conn):
    before = seed.summary(conn)["customers"]
    with pytest.raises(RuntimeError):
        with connection.transaction(conn):
            conn.execute(
                "INSERT INTO customers (shop_id, name, phone, created_at) VALUES (1, 'X', '+1-555-0199', 'now')"
            )
            raise RuntimeError("boom")
    assert seed.summary(conn)["customers"] == before
