import sqlite3
from datetime import timedelta

from frontdesk import clock
from frontdesk.db.connection import transaction
from frontdesk.tools.common import (
    find_fitting_parts,
    load_vehicle,
    reject_extra_args,
    require_vehicle_id,
    vehicle_desc,
)
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected

SERVICE_CODES = [
    "oil_change",
    "brake_pads_front",
    "brake_pads_rear",
    "tire_rotation",
    "wheel_alignment",
    "diagnostic",
    "battery_replacement",
    "state_inspection",
]

QUOTE_VALID_DAYS = 7

GET_QUOTE = {
    "name": "get_quote",
    "description": (
        "Price one or more services for one of the customer's vehicles, using the shop's menu "
        "and the parts that fit that vehicle. Returns a quote_id, a line per service (labor, "
        "part, whether the part must be ordered), the total, any deposit required, and how long "
        "the work takes. Use this whenever the customer asks what a job costs, and before booking. "
        "Always quote prices from this result; never estimate or adjust a price yourself. "
        "If the result has a next_step, follow it."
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
                "description": (
                    "Every service to price together, each once. Brake pads are per axle: "
                    "use brake_pads_front and/or brake_pads_rear. For a symptom without a clear fix (warning light, noise, leak), use 'diagnostic'."
                ),
            },
        },
        "required": ["vehicle_id", "service_codes"],
        "additionalProperties": False,
    },
}


def get_quote(conn: sqlite3.Connection, ctx: ToolContext, args: dict) -> dict:
    # 1. Validate the arguments the model sent.
    reject_extra_args(args, {"vehicle_id", "service_codes"})
    vehicle_id = require_vehicle_id(args)
    codes = args.get("service_codes")
    if not isinstance(codes, list) or not codes or not all(isinstance(c, str) for c in codes):
        raise ToolInputError("'service_codes' is required: a non-empty list like ['oil_change'].")
    unknown = [c for c in codes if c not in SERVICE_CODES]
    if unknown:
        raise ToolInputError(f"Unknown service code(s) {unknown}. Valid: {', '.join(SERVICE_CODES)}.")
    if len(set(codes)) != len(codes):
        raise ToolInputError("List each service once. For both axles use brake_pads_front and brake_pads_rear.")

    # 2. Load the vehicle (ownership-checked) and the shop's current menu.
    vehicle = load_vehicle(conn, ctx, vehicle_id)
    menu = {
        row["code"]: row
        for row in conn.execute(
            """SELECT id, code, name, labor_cents, duration_min, part_type, parts_billed, description
               FROM services WHERE shop_id = ? AND active = 1""",
            (ctx.shop_id,),
        )
    }
    not_offered = [c for c in codes if c not in menu]
    if not_offered:
        raise ToolRejected(f"The shop doesn't currently offer: {not_offered}.")

    # 3. Price each service. Every number comes from the DB.
    today = clock.now().date()
    lines = []  # what we store
    items = []  # what the model sees
    notes = []
    for code in codes:
        svc = menu[code]
        billed = bool(svc["parts_billed"])
        part_id, part_cents, needs_order, part_info = None, 0, False, None

        if svc["part_type"]:
            fits = find_fitting_parts(conn, ctx.shop_id, vehicle, svc["part_type"])
            if fits:
                part = fits[0]  # in-stock first, then cheapest
                part_id = part["id"]
                part_cents = part["price_cents"] if billed else 0
                needs_order = part["qty_on_hand"] == 0
                part_info = {
                    "sku": part["sku"],
                    "name": part["name"],
                    "billed_separately": billed,
                    "price_cents": part_cents,
                    "in_stock": not needs_order,
                    "order_lead_days": part["order_lead_days"] if needs_order else None,
                }
            else:
                part_info = {"status": "not_in_catalog", "billed_separately": billed}
                notes.append(
                    f"No {svc['part_type']} in our catalog fits a {vehicle_desc(vehicle)} "
                    f"(needed for {svc['name']})."
                )

        lines.append((svc["id"], part_id, svc["labor_cents"], part_cents, int(needs_order)))
        items.append({
            "service_code": code,
            "name": svc["name"],
            "description": svc["description"],
            "duration_min": svc["duration_min"],
            "labor_cents": svc["labor_cents"],
            "part": part_info,
            "line_total_cents": svc["labor_cents"] + part_cents,
        })

    # A billed part we can't price means we don't know the total.
    total_known = not any(
        item["part"] and item["part"].get("status") == "not_in_catalog" and item["part"]["billed_separately"]
        for item in items
    )
    total_cents = sum(item["line_total_cents"] for item in items)

    # 4. Deposit policy comes from the shop row, not from code or the model.
    shop = conn.execute(
        "SELECT deposit_threshold_cents, deposit_percent FROM shops WHERE id = ?", (ctx.shop_id,)
    ).fetchone()
    if total_known and total_cents > shop["deposit_threshold_cents"]:
        deposit_cents = total_cents * shop["deposit_percent"] // 100
    else:
        deposit_cents = 0 if total_known else None

    lead_days = [i["part"]["order_lead_days"] for i in items if i["part"] and i["part"].get("order_lead_days")]
    parts_ready_date = (today + timedelta(days=max(lead_days))).isoformat() if lead_days else None

    # 5. Save the quote so a booking can point back at exactly these prices.
    now = clock.now()
    expires_at = clock.to_db(now + timedelta(days=QUOTE_VALID_DAYS))
    with transaction(conn):
        quote_id = conn.execute(
            """INSERT INTO quotes (shop_id, customer_id, vehicle_id, vehicle_desc, total_cents,
                                   total_known, created_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (ctx.shop_id, ctx.customer_id, vehicle["id"], vehicle_desc(vehicle), total_cents,
             int(total_known), clock.to_db(now), expires_at),
        ).lastrowid
        conn.executemany(
            """INSERT INTO quote_items (quote_id, service_id, part_id, labor_cents, part_cents, part_needs_order)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [(quote_id, *line) for line in lines],
        )

    # 6. Tell the model what it can say and what to do next.
    next_steps = []
    if not total_known:
        next_steps.append(
            "Tell the customer the labor price and that the part price has to be confirmed. "
            "Do not estimate it. Use escalate_to_owner to get a parts price. "
            "This quote cannot be booked until then."
        )
    if parts_ready_date:
        next_steps.append(
            f"Some parts must be ordered. Tell the customer; the earliest the work can start is {parts_ready_date}."
        )

    result = {
        "quote_id": quote_id,
        "vehicle": vehicle_desc(vehicle),
        "items": items,
        "total_cents": total_cents,
        "total_known": total_known,
        "deposit_required_cents": deposit_cents,
        "duration_min": sum(item["duration_min"] for item in items),
        "parts_ready_date": parts_ready_date,
        "expires_at": expires_at,
    }
    if notes:
        result["notes"] = notes
    if next_steps:
        result["next_step"] = " ".join(next_steps)
    return result
