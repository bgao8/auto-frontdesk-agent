import sqlite3
from datetime import date, timedelta
from frontdesk import clock

from frontdesk.tools.common import (
    find_fitting_parts,
    load_vehicle,
    reject_extra_args,
    require_vehicle_id,
    vehicle_desc,
)
from frontdesk.scheduling import find_options, MAX_AHEAD
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.get_quote import SERVICE_CODES


FIND_OPEN_SLOTS = {
    "name": "find_open_slots",
    "description": (
        "Find when the shop can do one or more services for one of the customer's vehicles. "
        "Returns up to 5 options, earliest first, each with a drop-off time (when the customer "
        "brings the car) and a pickup time (when it's ready). Takes parts on order into account. "
        "Use this when the customer asks about availability, and before booking. Only offer "
        "times from this result; never suggest a time yourself. If the result has a next_step, "
        "follow it."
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
            "service_codes": {
                "type": "array",
                "items": {"type": "string", "enum": SERVICE_CODES},
                "minItems": 1,
                "uniqueItems": True,
                "description": "Every service to do in this visit, each once.",
            },
            "preferred_date": {
                "type": "string",
                "description": (
                    "Optional, YYYY-MM-DD. Search from this day on, e.g. when the customer asks about "
                    "a specific day. Leave out to get the earliest openings."
                ),
            },
        },
        "required": ["vehicle_id", "service_codes"],
        "additionalProperties": False,
      },
}


def find_open_slots(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    reject_extra_args(args, {"vehicle_id", "service_codes", "preferred_date"})
    vehicle_id = require_vehicle_id(args)
    codes = args.get("service_codes")
    if not isinstance(codes, list) or not codes or not all(isinstance(c, str) for c in codes):
        raise ToolInputError("'service_codes' is required: a non-empty list like ['oil_change'].")
    unknown = [c for c in codes if c not in SERVICE_CODES]
    if unknown:
        raise ToolInputError(f"Unknown service code(s) {unknown}. Valid: {', '.join(SERVICE_CODES)}.")
    if len(set(codes)) != len(codes):
        raise ToolInputError("List each service once.")

    today = clock.now().date()
    preferred = args.get("preferred_date")
    if preferred is None:
        start_day = today
    else:
        try:
            start_day = date.fromisoformat(preferred)
        except (TypeError, ValueError):
            raise ToolInputError("'preferred_date' must be a date like '2026-12-04'.")
        
    last_day = (clock.now() + MAX_AHEAD).date()
    if start_day > last_day:
        raise ToolRejected(
            f"We only book up to 30 days ahead (through {last_day:%A, %b %-d}). "
            "Ask the customer for an earlier date."
        )

    vehicle = load_vehicle(conn, ctx, vehicle_id)

    wait_days = _parts_wait_days(conn, ctx.shop_id, vehicle, codes)
    start_day = max(start_day, today + timedelta(days=wait_days))

    try:
        options = find_options(conn, ctx.shop_id, codes, start_day)
    except ValueError as e:
        raise ToolRejected(str(e))

    result = {
        "vehicle": vehicle_desc(vehicle),
        "service_codes": codes,
        "parts_wait_days": wait_days,
        "options": [
            {
                "drop_off": clock.to_db(o.drop_off),
                "pickup": clock.to_db(o.pickup),
                "day": o.drop_off.strftime("%A, %b %-d"),
                "drop_off_time": o.drop_off.strftime("%-I:%M %p"),
                "pickup_time": o.pickup.strftime("%-I:%M %p"),
            }
            for o in options
        ],
    }
    if not options:
        result["next_step"] = (
            "No openings in the next 30 days for these services together. Offer to book them "
            "on separate days, or escalate to the owner."
        )
    elif wait_days:
        result["next_step"] = f"A part must be ordered ({wait_days} days), so earlier days aren't offered. Tell the customer."
    return result


def _parts_wait_days(conn, shop_id: int, vehicle, codes: list[str]) -> int:
    """Days until every needed part is in stock: 0 if all in stock, else the longest order lead time.
    Uses the same part get_quote picks (in-stock first, then cheapest)."""
    marks = ",".join("?" * len(codes))
    rows = conn.execute(
        f"SELECT part_type FROM services WHERE shop_id = ? AND code IN ({marks}) AND part_type IS NOT NULL",
        (shop_id, *codes),
    ).fetchall()
    wait = 0
    for r in rows:
        fits = find_fitting_parts(conn, shop_id, vehicle, r["part_type"])
        if fits and fits[0]["qty_on_hand"] == 0:
            wait = max(wait, fits[0]["order_lead_days"])
    return wait