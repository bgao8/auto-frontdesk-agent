import sqlite3

from frontdesk import clock
from frontdesk.tools.common import reject_extra_args
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import _booking_result

LIST_MY_BOOKINGS = {
    "name": "list_my_bookings",
    "description": (
        "List the current customer's upcoming bookings, soonest first, each with its booking_id, "
        "vehicle, services, times, total, and status. Use this when the customer asks what they "
        "have booked, and before cancelling a booking whose booking_id you don't already have. "
        "Takes no arguments. If the result has a next_step, follow it."
    ),
    "input_schema": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
}


def list_my_bookings(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    reject_extra_args(args, set())

    # Who is asking comes from ctx, never from the model. end_at (not start_at) keeps a job
    # that's in the shop right now on the list.
    rows = conn.execute(
        """SELECT id FROM appointments
           WHERE customer_id = ? AND shop_id = ? AND status IN ('pending', 'confirmed') AND end_at >= ?
           ORDER BY start_at, id""",
        (ctx.customer_id, ctx.shop_id, clock.to_db(clock.now())),
    ).fetchall()

    result = {"bookings": [_booking_result(conn, row["id"]) for row in rows]}
    if not rows:
        result["next_step"] = "Tell the customer they have no upcoming bookings."
    return result
