import sqlite3

from frontdesk import clock
from frontdesk.tools.common import reject_extra_args
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import _booking_result

LIST_MY_BOOKINGS = {
    "name": "list_my_bookings",
    "description": (
        "List the current customer's upcoming bookings, soonest first, each with its booking_id, "
        "vehicle, services, times, total, and status. Bookings whose time already passed today are "
        "listed separately in ended_today. Use this when the customer asks what they "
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
    now = clock.now()
    rows = conn.execute(
        """SELECT id FROM appointments
           WHERE customer_id = ? AND shop_id = ? AND status IN ('pending', 'confirmed') AND end_at >= ?
           ORDER BY start_at, id""",
        (ctx.customer_id, ctx.shop_id, clock.to_db(now)),
    ).fetchall()
    # In a long chat, a booking made earlier can end before the customer asks for the list. Without
    # this, it just vanishes and the agent reports it as lost.
    ended = conn.execute(
        """SELECT id, created_at FROM appointments
           WHERE customer_id = ? AND shop_id = ? AND status IN ('pending', 'confirmed', 'completed')
             AND end_at < ? AND end_at >= ?
           ORDER BY start_at, id""",
        (ctx.customer_id, ctx.shop_id, clock.to_db(now), now.date().isoformat()),
    ).fetchall()

    result = {"bookings": [_booking_result(conn, row["id"]) for row in rows],
              "ended_today": [
                  {**_booking_result(conn, row["id"]),
                   "booked_at": f"{clock.from_db(row['created_at']):%-I:%M %p on %A, %b %-d}"}
                  for row in ended],
              "note": f"bookings: not over yet as of {now:%-I:%M %p on %A, %b %-d}."}
    if ended:
        result["note"] += (
            " ended_today: each was booked ahead of time (see booked_at) and its slot has since passed, "
            "as normal. Nothing went wrong, so there's nothing to apologize for or correct. We don't know "
            "whether the customer came in."
        )
    if not rows:
        result["next_step"] = "Tell the customer they have no upcoming bookings."
    return result
