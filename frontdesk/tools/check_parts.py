import sqlite3

from frontdesk.tools.common import (
    find_fitting_parts,
    load_vehicle,
    reject_extra_args,
    require_vehicle_id,
    vehicle_desc,
)
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError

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
    reject_extra_args(args, {"vehicle_id", "part_type"})
    vehicle_id = require_vehicle_id(args)
    part_type = args.get("part_type")
    if part_type not in PART_TYPES:
        raise ToolInputError(f"'part_type' must be one of: {', '.join(PART_TYPES)}.")

    # 2. Load the vehicle (ownership-checked against ctx.customer_id).
    vehicle = load_vehicle(conn, ctx, vehicle_id)

    # 3. Find parts of this type that fit this vehicle.
    rows = find_fitting_parts(conn, ctx.shop_id, vehicle, part_type)

    # 4. Build the result. No match is a valid answer, not an error.
    result = {
        "vehicle": vehicle_desc(vehicle),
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
            f"No {part_type} in our catalog fits a {vehicle_desc(vehicle)}. "
            "Don't guess a price; offer to have the owner check with a supplier."
        )
    return result
