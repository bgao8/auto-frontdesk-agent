"""modify_booking: move an existing booking, change its services, or both.

The model picks *which* booking, *when* (a drop_off from find_open_slots) and *what* (a quote_id
from get_quote). Code decides the rest, inside one BEGIN IMMEDIATE transaction, so a rejected
change leaves the original booking exactly as it was:
  1. The booking must be this customer's, active, and at least 2 hours away.
  2. A time-only move keeps the agreed prices, deposit, and status. New services need a new quote,
     checked like create_booking does, so the customer has seen a real price.
  3. The time is re-checked against the same rules as a new booking, ignoring this booking's own
     lifts and mechanics.
"""

import sqlite3

from frontdesk import clock
from frontdesk.db.connection import transaction
from frontdesk.scheduling import MIN_LEAD, capacity, day_usage, load_services, opening_hours, place
from frontdesk.tools.common import load_booking, load_vehicle, reject_extra_args, require_booking_id
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import (
    _booking_result,
    _check_drop_off,
    _check_quote,
    _deposit_cents,
    _load_quote,
)
from frontdesk.tools.errors import ToolInputError, ToolRejected

MODIFY_BOOKING = {
    "name": "modify_booking",
    "description": (
        "Change one of the customer's existing bookings: move it to a new time, change its "
        "services, or both at once. To move it, pass a drop_off from find_open_slots (called with "
        "this booking_id). To add or drop services, first call get_quote with every service the "
        "booking should end up with, then pass that quote_id. Leave out whatever isn't changing. "
        "Only call this after the customer has clearly agreed to the new time and any new price. "
        "Use this instead of cancelling and booking again. If the change is rejected, the original "
        "booking still stands. If the result has a next_step, follow it."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "booking_id": {
                "type": "integer",
                "description": "The booking to change, from list_my_bookings or create_booking. Never guess an id.",
            },
            "drop_off": {
                "type": "string",
                "description": (
                    "The new drop_off, copied exactly from find_open_slots (format "
                    "YYYY-MM-DDTHH:MM:SS). Leave out to keep the current time."
                ),
            },
            "quote_id": {
                "type": "integer",
                "description": (
                    "From get_quote, for the full new list of services. Leave out to keep the "
                    "current services and price."
                ),
            },
        },
        "required": ["booking_id"],
        "additionalProperties": False,
    },
}


def modify_booking(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    # 1. Validate the arguments the model sent.
    reject_extra_args(args, {"booking_id", "drop_off", "quote_id"})
    booking_id = require_booking_id(args)
    if "drop_off" not in args and "quote_id" not in args:
        raise ToolInputError("Nothing to change. Pass a new drop_off, a new quote_id, or both.")
    quote_id = args.get("quote_id")
    if "quote_id" in args and (not isinstance(quote_id, int) or isinstance(quote_id, bool)):
        raise ToolInputError("'quote_id' must be an integer from get_quote.")
    new_drop_off = None
    if "drop_off" in args:
        try:
            new_drop_off = clock.from_db(args["drop_off"])
        except (TypeError, ValueError):
            raise ToolInputError("'drop_off' must be a drop_off value from find_open_slots, like '2026-12-03T10:00:00'.")

    now = clock.now()
    with transaction(conn):
        # 2. The booking: this customer's, and still changeable.
        booking = load_booking(conn, ctx, booking_id)
        if booking["status"] not in ("pending", "confirmed"):
            raise ToolRejected(f"This booking is {booking['status']}, so it can't be changed.")

        old_drop_off = clock.from_db(booking["start_at"])
        drop_off = new_drop_off or old_drop_off
        new_services = quote_id is not None and quote_id != booking["quote_id"]
        changed = new_services or drop_off != old_drop_off

        if changed:  # otherwise it's a repeat of a change already made: safe, nothing to do
            if old_drop_off < now + MIN_LEAD:
                raise ToolRejected("Bookings can't be changed less than 2 hours before drop-off, or after it. "
                                   "Tell the customer the owner will follow up.")

            # 3. What the booking will contain, and at what price.
            if new_services:
                items = _quoted_items(conn, ctx, booking, quote_id, now)
                subtotal = sum(it["labor_cents"] + it["part_cents"] for it in items)
                deposit = _deposit_cents(conn, ctx.shop_id, subtotal)
                status = "pending" if deposit else "confirmed"
            else:
                items = conn.execute(
                    """SELECT ai.service_id, ai.part_id, ai.labor_cents, ai.part_cents, s.code
                       FROM appointment_items ai JOIN services s ON s.id = ai.service_id
                       WHERE ai.appointment_id = ?""",
                    (booking_id,),
                ).fetchall()
                quote_id, subtotal = booking["quote_id"], booking["subtotal_cents"]
                deposit, status = booking["deposit_cents"], booking["status"]

            # 4. The time: same rules as a new booking, but this booking doesn't block itself.
            codes = [it["code"] for it in items]
            vehicle = load_vehicle(conn, ctx, booking["vehicle_id"])
            _check_drop_off(conn, ctx.shop_id, vehicle, codes, drop_off, now, booking)
            day = drop_off.date()
            opens, closes = opening_hours(conn, ctx.shop_id, day)
            option = place(opens, closes, drop_off, load_services(conn, ctx.shop_id, codes),
                           day_usage(conn, ctx.shop_id, day, exclude_booking_id=booking_id),
                           capacity(conn, ctx.shop_id))
            if option is None:
                raise ToolRejected("The job doesn't fit at that time; the original booking still stands. Call "
                                   "find_open_slots with this booking_id and offer the customer the options.")

            # 5. Update the booking and replace its time blocks.
            conn.execute(
                """UPDATE appointments
                   SET quote_id = ?, start_at = ?, end_at = ?, status = ?, subtotal_cents = ?,
                       total_cents = ? - discount_cents, deposit_cents = ?, updated_at = ?
                   WHERE id = ?""",
                (quote_id, clock.to_db(option.drop_off), clock.to_db(option.pickup), status, subtotal,
                 subtotal, deposit, clock.to_db(now), booking_id),
            )
            by_service = {it["service_id"]: it for it in items}
            conn.execute("DELETE FROM appointment_items WHERE appointment_id = ?", (booking_id,))
            conn.executemany(
                """INSERT INTO appointment_items (appointment_id, service_id, part_id, labor_cents,
                                                  part_cents, start_at, end_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [(booking_id, b.service_id, by_service[b.service_id]["part_id"],
                  by_service[b.service_id]["labor_cents"], by_service[b.service_id]["part_cents"],
                  clock.to_db(b.start), clock.to_db(b.end))
                 for b in option.time_blocks],
            )

    result = _booking_result(conn, booking_id)
    if not changed:
        result["next_step"] = "The booking already matches this; nothing changed. Tell the customer its details."
    elif result["status"] == "pending":
        result["next_step"] = (
            f"Changed, but pending until a deposit of {result['deposit_required_cents']} cents is paid. Tell "
            "the customer the new details, that the time is held, and that the shop will send a payment link."
        )
    else:
        result["next_step"] = "Changed and confirmed. Tell the customer the day, drop-off and pickup times, and the total."
    return result


def _quoted_items(conn, ctx: ToolContext, booking, quote_id: int, now) -> list[sqlite3.Row]:
    """Items of the new quote, if it can replace what's on the booking."""
    quote = _load_quote(conn, ctx, quote_id)
    if quote["vehicle_id"] != booking["vehicle_id"]:
        raise ToolRejected("That quote is for a different vehicle than this booking. Call get_quote for the booked vehicle.")
    used = conn.execute(
        "SELECT 1 FROM appointments WHERE quote_id = ? AND status IN ('pending', 'confirmed')", (quote_id,)
    ).fetchone()
    if used:
        raise ToolRejected("That quote is already used by another booking. Call get_quote again.")
    if booking["discount_cents"]:
        raise ToolRejected("This booking has an owner-approved discount, so its services can't be changed here. "
                           "Tell the customer the owner will follow up.")
    return _check_quote(conn, quote, now)
