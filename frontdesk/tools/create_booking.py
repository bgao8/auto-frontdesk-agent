"""create_booking: book a quoted job at a drop-off time from find_open_slots.

The model picks *what* (a quote_id from get_quote) and *when* (a drop_off from find_open_slots).
Code decides everything else, inside one BEGIN IMMEDIATE transaction:
  1. The quote must belong to this customer, be unexpired, and have a known total.
  2. A quote books once: asking again returns the existing booking (safe to retry).
  3. Prices are recomputed from the DB; if any changed since the quote, the booking is refused.
  4. The drop-off is re-checked against hours, notice, the 30-day window, parts on order, and
     capacity, with the write lock held, so two customers can't both take the last lift.
  5. Deposit over the shop's threshold -> status 'pending' until paid; otherwise 'confirmed'.
"""

import sqlite3
from datetime import timedelta

from frontdesk import clock
from frontdesk.db.connection import transaction
from frontdesk.scheduling import (
    GRID,
    MAX_AHEAD,
    MIN_LEAD,
    _round_up,
    capacity,
    day_usage,
    load_services,
    opening_hours,
    place,
)
from frontdesk.tools.common import load_vehicle, reject_extra_args, vehicle_desc
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.find_open_slots import _parts_wait_days

CREATE_BOOKING = {
    "name": "create_booking",
    "description": (
        "Book a quoted job at one of the drop-off times from find_open_slots. Takes the quote_id "
        "from get_quote and the exact drop_off value of the option the customer chose. Only call "
        "this after the customer has clearly agreed to that price and that time; never book on "
        "your own initiative. Returns the booking with its times, total, any deposit, and status. "
        "Asking again with the same quote returns the existing booking instead of a second one. "
        "If the result has a next_step, follow it."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "quote_id": {
                "type": "integer",
                "description": "The quote_id returned by get_quote for exactly the services being booked.",
            },
            "drop_off": {
                "type": "string",
                "description": (
                    "The drop_off value of the chosen option from find_open_slots, copied exactly "
                    "(format YYYY-MM-DDTHH:MM:SS). Never make up a time."
                ),
            },
        },
        "required": ["quote_id", "drop_off"],
        "additionalProperties": False,
    },
}


def create_booking(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    # 1. Validate the arguments the model sent.
    reject_extra_args(args, {"quote_id", "drop_off"})
    quote_id = args.get("quote_id")
    if not isinstance(quote_id, int) or isinstance(quote_id, bool):
        raise ToolInputError("'quote_id' is required and must be an integer from get_quote.")
    try:
        drop_off = clock.from_db(args.get("drop_off"))
    except (TypeError, ValueError):
        raise ToolInputError("'drop_off' must be a drop_off value from find_open_slots, like '2026-12-03T10:00:00'.")

    now = clock.now()
    with transaction(conn):  # BEGIN IMMEDIATE: holds the write lock from here to commit
        # 2. The quote: this customer's only, same message whether missing or someone else's.
        quote = _load_quote(conn, ctx, quote_id)

        # 3. A quote books once. Asking again (a retry, or the model repeating itself) is safe.
        existing = conn.execute(
            "SELECT id FROM appointments WHERE quote_id = ? AND status IN ('pending', 'confirmed')",
            (quote_id,),
        ).fetchone()
        if existing:
            result = _booking_result(conn, existing["id"])
            result["next_step"] = ("This quote is already booked; nothing new was created. Tell the "
                                   "customer the existing booking's details.")
            return result

        # 4. Still valid, and prices come from the DB, never from the model. If they moved, re-quote.
        items = _check_quote(conn, quote, now)
        vehicle = load_vehicle(conn, ctx, quote["vehicle_id"])

        # 5. The time: the same rules as find_open_slots, re-checked with the lock held.
        codes = [it["code"] for it in items]
        _check_drop_off(conn, ctx.shop_id, vehicle, codes, drop_off, now)
        services = load_services(conn, ctx.shop_id, codes)
        opens, closes = opening_hours(conn, ctx.shop_id, drop_off.date())
        option = place(opens, closes, drop_off, services,
                       day_usage(conn, ctx.shop_id, drop_off.date()), capacity(conn, ctx.shop_id))
        if option is None:
            raise ToolRejected("That time is no longer available. Call find_open_slots again and "
                               "offer the customer the new options.")

        # 6. Deposit policy from the shop row; status follows from it.
        subtotal = sum(it["labor_cents"] + it["part_cents"] for it in items)
        deposit = _deposit_cents(conn, ctx.shop_id, subtotal)
        status = "pending" if deposit else "confirmed"

        # 7. Write the appointment and one time block per service.
        ts = clock.to_db(now)
        appointment_id = conn.execute(
            """INSERT INTO appointments (shop_id, customer_id, vehicle_id, quote_id, start_at, end_at,
                                         status, subtotal_cents, total_cents, deposit_cents,
                                         created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ctx.shop_id, ctx.customer_id, vehicle["id"], quote_id, clock.to_db(option.drop_off),
             clock.to_db(option.pickup), status, subtotal, subtotal, deposit, ts, ts),
        ).lastrowid
        by_service = {it["service_id"]: it for it in items}
        conn.executemany(
            """INSERT INTO appointment_items (appointment_id, service_id, part_id, labor_cents,
                                              part_cents, start_at, end_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [(appointment_id, b.service_id, by_service[b.service_id]["part_id"],
              by_service[b.service_id]["labor_cents"], by_service[b.service_id]["part_cents"],
              clock.to_db(b.start), clock.to_db(b.end))
             for b in option.time_blocks],
        )

    result = _booking_result(conn, appointment_id)
    if status == "pending":
        result["next_step"] = (
            f"Booked, but pending until a deposit of {deposit} cents is paid. Tell the customer the "
            "time is held and the shop will send a payment link; it's confirmed once paid."
        )
    else:
        result["next_step"] = "Booked and confirmed. Tell the customer the day, drop-off and pickup times, and the total."
    return result


def _load_quote(conn, ctx: ToolContext, quote_id: int) -> sqlite3.Row:
    """This customer's quote only; same message whether it's missing or someone else's."""
    quote = conn.execute(
        "SELECT * FROM quotes WHERE id = ? AND customer_id = ? AND shop_id = ?",
        (quote_id, ctx.customer_id, ctx.shop_id),
    ).fetchone()
    if quote is None:
        raise ToolRejected(f"No quote {quote_id} for this customer. Use a quote_id from get_quote.")
    return quote


def _check_quote(conn, quote: sqlite3.Row, now) -> list[sqlite3.Row]:
    """The quote's items, if it can still be booked: unexpired, total known, prices unchanged."""
    if clock.from_db(quote["expires_at"]) < now:
        raise ToolRejected("This quote has expired. Call get_quote again for current prices.")
    if not quote["total_known"]:
        raise ToolRejected("This quote has a part with no known price and can't be booked. "
                           "Get the part price from the owner first.")
    items = conn.execute(
        """SELECT qi.service_id, qi.part_id, qi.labor_cents, qi.part_cents, s.code,
                  s.labor_cents AS labor_now, s.parts_billed, p.price_cents AS part_price_now
           FROM quote_items qi
           JOIN services s ON s.id = qi.service_id
           LEFT JOIN parts p ON p.id = qi.part_id
           WHERE qi.quote_id = ?""",
        (quote["id"],),
    ).fetchall()
    for it in items:
        part_now = (it["part_price_now"] or 0) if it["parts_billed"] else 0
        if it["labor_now"] != it["labor_cents"] or part_now != it["part_cents"]:
            raise ToolRejected("Prices changed since this quote. Call get_quote again and confirm "
                               "the new price with the customer.")
    return items


def _deposit_cents(conn, shop_id: int, subtotal: int) -> int:
    """Shop policy: a percentage of the total, only when it's over the threshold."""
    shop = conn.execute(
        "SELECT deposit_threshold_cents, deposit_percent FROM shops WHERE id = ?", (shop_id,)
    ).fetchone()
    return subtotal * shop["deposit_percent"] // 100 if subtotal > shop["deposit_threshold_cents"] else 0


def _check_drop_off(conn, shop_id: int, vehicle, codes: list[str], drop_off, now, booking=None) -> None:
    """The rules find_open_slots applies, so a time it would never offer can't be booked.
    `booking` is the one being changed, if any."""
    if drop_off.minute % 30 or drop_off.second:
        raise ToolRejected("Drop-offs are on the hour or half hour. Use a drop_off from find_open_slots.")
    if drop_off < _round_up(now + MIN_LEAD):
        raise ToolRejected("That time is too soon (we need 2 hours' notice) or already past. "
                           "Call find_open_slots for current options.")
    if drop_off.date() > (now + MAX_AHEAD).date():
        raise ToolRejected("We only book up to 30 days ahead.")
    wait_days = _parts_wait_days(conn, shop_id, vehicle, codes, booking)
    if drop_off.date() < now.date() + timedelta(days=wait_days):
        raise ToolRejected(f"A part has to be ordered ({wait_days} days), so that day is too early. "
                           "Call find_open_slots for options after it arrives.")
    hours = opening_hours(conn, shop_id, drop_off.date())
    if hours is None or not (hours[0] <= drop_off < hours[1]) or (drop_off - hours[0]) % GRID:
        raise ToolRejected("The shop isn't open then. Use a drop_off from find_open_slots.")


def _booking_result(conn, appointment_id: int) -> dict:
    a = conn.execute(
        """SELECT a.*, v.year, v.make, v.model FROM appointments a
           LEFT JOIN vehicles v ON v.id = a.vehicle_id WHERE a.id = ?""",
        (appointment_id,),
    ).fetchone()
    blocks = conn.execute(
        """SELECT s.code, s.name, ai.start_at, ai.end_at, ai.labor_cents + ai.part_cents AS price_cents
           FROM appointment_items ai JOIN services s ON s.id = ai.service_id
           WHERE ai.appointment_id = ? ORDER BY ai.start_at""",
        (appointment_id,),
    ).fetchall()
    drop_off, pickup = clock.from_db(a["start_at"]), clock.from_db(a["end_at"])
    return {
        "booking_id": a["id"],
        "status": a["status"],
        "vehicle": vehicle_desc(a) if a["year"] else None,
        "day": drop_off.strftime("%A, %b %-d"),
        "drop_off": a["start_at"],
        "pickup": a["end_at"],
        "drop_off_time": drop_off.strftime("%-I:%M %p"),
        "pickup_time": pickup.strftime("%-I:%M %p"),
        "services": [{"code": b["code"], "name": b["name"], "price_cents": b["price_cents"],
                      "start": b["start_at"], "end": b["end_at"]} for b in blocks],
        "total_cents": a["total_cents"],
        "deposit_required_cents": a["deposit_cents"],
    }
