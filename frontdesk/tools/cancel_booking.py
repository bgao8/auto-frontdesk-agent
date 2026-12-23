import sqlite3

from frontdesk import clock
from frontdesk.db.connection import transaction
from frontdesk.scheduling import MIN_LEAD
from frontdesk.tools.common import load_booking, reject_extra_args, require_booking_id
from frontdesk.tools.context import ToolContext
from frontdesk.tools.create_booking import _booking_result
from frontdesk.tools.errors import ToolRejected


CANCEL_BOOKING = {
    "name": "cancel_booking",
    "description": (
        "Cancel one of the customer's existing bookings (appointments). Before calling this, always "
        "send a message asking the customer to confirm they want to cancel, and wait for their yes. "
        "If they have more than one booking, first show all of them in a table with time and booked "
        "job columns, so they can pick which one. After this tool succeeds, send a final message "
        "telling the customer the booking is cancelled."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "booking_id": {
                "type": "integer",
                "description": "The booking_id to cancel, from list_my_bookings or create_booking. Never guess an id."
            },
        },
        "required": ["booking_id"],
        "additionalProperties": False,
    },
}

def cancel_booking(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    reject_extra_args(args, {"booking_id"})

    booking_id = require_booking_id(args)

    with transaction(conn):
        booking = load_booking(conn, ctx, booking_id)
        if booking["status"] == "completed":
            raise ToolRejected("That job is already completed, so it can't be cancelled.")

        already_cancelled = booking["status"] == "cancelled"
        if not already_cancelled:
            # Also covers drop-offs already past. Checked after "already cancelled" so retries stay safe.
            if clock.from_db(booking["start_at"]) < clock.now() + MIN_LEAD:
                raise ToolRejected("Bookings can't be cancelled less than 2 hours before drop-off, or after it. "
                                   "Tell the customer the owner will follow up.")
            conn.execute(
                "UPDATE appointments SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (clock.to_db(clock.now()), booking_id),
            )

    result = _booking_result(conn, booking_id)
    if already_cancelled:
        result["next_step"] = "This booking was already cancelled; nothing changed. Tell the customer."
    else:
        result["next_step"] = "Cancelled. Tell the customer which booking was cancelled."
    return result
