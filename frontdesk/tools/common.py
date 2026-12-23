"""Helpers shared by several tools, so they validate and look things up the same way."""

import sqlite3

from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected


def reject_extra_args(args: dict, allowed: set[str]) -> None:
    extra = set(args) - allowed
    if extra:
        raise ToolInputError(f"Unknown argument(s): {sorted(extra)}. Allowed: {', '.join(sorted(allowed))}.")


def require_vehicle_id(args: dict) -> int:
    vehicle_id = args.get("vehicle_id")
    # bool is a subclass of int in Python, so True would otherwise pass as 1.
    if not isinstance(vehicle_id, int) or isinstance(vehicle_id, bool):
        raise ToolInputError("'vehicle_id' is required and must be an integer.")
    return vehicle_id


def load_vehicle(conn: sqlite3.Connection, ctx: ToolContext, vehicle_id: int) -> sqlite3.Row:
    """The vehicle, but only if it belongs to the customer we're talking to.

    customer_id comes from ctx (our code), never from args (the model). The
    message is the same whether the id doesn't exist or belongs to someone
    else, so the model can't probe other customers' vehicles.
    """
    vehicle = conn.execute(
        "SELECT id, year, make, model FROM vehicles WHERE id = ? AND customer_id = ?",
        (vehicle_id, ctx.customer_id),
    ).fetchone()
    if vehicle is None:
        raise ToolRejected(
            f"No vehicle with id {vehicle_id} on file for this customer. "
            "Use an id from the customer's vehicle list. If the car isn't listed, ask for its year, "
            "make, and model, and say the owner will follow up."
        )
    return vehicle


def require_booking_id(args: dict) -> int:
    booking_id = args.get("booking_id")
    if not isinstance(booking_id, int) or isinstance(booking_id, bool):
        raise ToolInputError("'booking_id' is required and must be an integer.")
    return booking_id


def load_booking(conn: sqlite3.Connection, ctx: ToolContext, booking_id: int) -> sqlite3.Row:
    """The booking, but only if it belongs to the customer we're talking to. Same message
    whether it's missing or someone else's, so ids can't be probed."""
    booking = conn.execute(
        "SELECT * FROM appointments WHERE id = ? AND customer_id = ? AND shop_id = ?",
        (booking_id, ctx.customer_id, ctx.shop_id),
    ).fetchone()
    if booking is None:
        raise ToolRejected(f"No booking {booking_id} for this customer.")
    return booking


def vehicle_desc(vehicle: sqlite3.Row) -> str:
    return f"{vehicle['year']} {vehicle['make']} {vehicle['model']}"


def find_fitting_parts(conn: sqlite3.Connection, shop_id: int, vehicle: sqlite3.Row, part_type: str) -> list[sqlite3.Row]:
    """Parts of `part_type` that fit `vehicle`, in-stock first, then cheapest first."""
    return conn.execute(
        """
        SELECT p.id, p.sku, p.name, p.price_cents, p.qty_on_hand, p.order_lead_days
        FROM parts p
        JOIN part_fitments f ON f.part_id = p.id
        WHERE p.shop_id = ?
            AND p.part_type = ?
            AND f.make = ? COLLATE NOCASE
            AND f.model = ? COLLATE NOCASE
            AND ? BETWEEN f.year_from AND f.year_to
            ORDER BY p.qty_on_hand > 0 DESC, p.price_cents
        """,
        (shop_id, part_type, vehicle["make"], vehicle["model"], vehicle["year"]),
    ).fetchall()
