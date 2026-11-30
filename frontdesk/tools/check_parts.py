import sqlite3

from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected

PART_TYPES = ["oil_filter", "battery", "brake_pads_front", "brake_pads_rear"]

CHECK_PARTS = {
    "name": "check_parts",
    "description": (
        "Look up parts that fit one of the customer's vehicles. Returns each matching part "
        "with its price, quantity in stock, and, if it's out of stock, how many days it takes "
        "to order. Use this when the customer asks whether a part is in stock or fits their car. "
        "Do not use it to price a whole job (use get_quote) or to find appointment times "
        "(use search_availability)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "vehicle_id": {
                "type": "integer",
                "description": (
                    "ID of the customer's vehicle, taken from the vehicles listed in the system prompt "
                    "or returned by add_vehicle. Never guess an ID."
                ),
            },
            "part_type": {
                "type": "string",
                "enum": PART_TYPES,
                "description": (
                    "Which kind of part to look up. If the customer just says 'brakes' without an axle, "
                    "check both brake_pads_front and brake_pads_rear, or ask which one."
                ),
            },
        },
        "required": ["vehicle_id", "part_type"],
        "additionalProperties": False,
    },
}


def check_parts(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    # 1. Validate the arguments the model sent.
    extra = set(args) - {"vehicle_id", "part_type"}
    if extra:
        raise ToolInputError(f"Unknown argument(s): {sorted(extra)}. Allowed: vehicle_id, part_type.")

    vehicle_id = args.get("vehicle_id")
    # bool is a subclass of int in Python, so True would otherwise pass as 1.
    if not isinstance(vehicle_id, int) or isinstance(vehicle_id, bool):
        raise ToolInputError("'vehicle_id' is required and must be an integer.")

    part_type = args.get("part_type")
    if part_type not in PART_TYPES:
        raise ToolInputError(f"'part_type' must be one of: {', '.join(PART_TYPES)}.")

    # 2. Load the vehicle, but only if it belongs to the customer we're talking to.
    #    customer_id comes from ctx (our code), never from args (the model).
    vehicle = conn.execute(
        "SELECT year, make, model FROM vehicles WHERE id = ? AND customer_id = ?",
        (vehicle_id, ctx.customer_id),
    ).fetchone()
    if vehicle is None:
        # Same message whether the id doesn't exist or belongs to someone else,
        # so the model can't probe other customers' vehicles.
        raise ToolRejected(
            f"No vehicle with id {vehicle_id} on file for this customer. "
            "Use an id from the customer's vehicle list, or add_vehicle for a new car."
        )

    # 3. Find parts of this type that fit this vehicle.
    rows = conn.execute(
        """
        SELECT p.sku, p.name, p.price_cents, p.qty_on_hand, p.order_lead_days
        FROM parts p
        JOIN part_fitments f ON f.part_id = p.id
        WHERE p.shop_id = ?
          AND p.part_type = ?
          AND f.make = ? COLLATE NOCASE
          AND f.model = ? COLLATE NOCASE
          AND ? BETWEEN f.year_from AND f.year_to
        ORDER BY p.price_cents
        """,
        (ctx.shop_id, part_type, vehicle["make"], vehicle["model"], vehicle["year"]),
    ).fetchall()

    # 4. Build the result. No match is a valid answer, not an error.
    vehicle_desc = f"{vehicle['year']} {vehicle['make']} {vehicle['model']}"
    result = {
        "vehicle": vehicle_desc,
        "part_type": part_type,
        "parts": [
            {
                "sku": r["sku"],
                "name": r["name"],
                "price_cents": r["price_cents"],
                "qty_on_hand": r["qty_on_hand"],
                "in_stock": r["qty_on_hand"] > 0,
                # Only meaningful when it has to be ordered.
                "order_lead_days": None if r["qty_on_hand"] > 0 else r["order_lead_days"],
            }
            for r in rows
        ],
    }
    if not rows:
        result["note"] = (
            f"No {part_type} in our catalog fits a {vehicle_desc}. "
            "Don't guess a price; offer to have the owner check with a supplier."
        )
    return result
