import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from frontdesk import clock


GRID = timedelta(minutes=30)
MIN_LEAD = timedelta(hours=2)
MAX_AHEAD = timedelta(days=30)
MAX_GAP = timedelta(hours=2)


@dataclass 
class Block:
    service_id: int
    start: datetime
    end: datetime


@dataclass
class TimeOption:
    time_blocks: list[Block]

    @property
    def drop_off(self) -> datetime:
        return self.time_blocks[0].start

    @property
    def pickup(self) -> datetime:
        return self.time_blocks[-1].end


def load_services(conn: sqlite3.Connection, shop_id: int, codes: list[str]) -> list[dict]:
    """The requested services, sorted by `sequence`.
    Each: {"id", "code", "minutes", "sequence", "needs": {resource_type_id: quantity}}.
    Duplicate, unknown, or inactive code -> raise ValueError (the tool turns it into an error
    the model can act on)."""
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate service codes")

    services = []
    for code in codes:
        rows = conn.execute(
            """SELECT s.id, s.code, s.duration_min, s.sequence, sr.resource_type_id, sr.quantity
            FROM services s
            JOIN service_resources sr ON s.id = sr.service_id
            WHERE s.shop_id = ? AND s.code = ? AND s.active = 1""", (shop_id, code),
        ).fetchall()

        if not rows:
            raise ValueError(f"unknown service: {code}")

        first = rows[0]
        services.append({
            "id": first["id"],
            "code": first["code"],
            "minutes": first["duration_min"],
            "sequence": first["sequence"], 
            "needs": {r["resource_type_id"]: r["quantity"] for r in rows}
        })

    return sorted(services, key=lambda s: s["sequence"])


def capacity(conn, shop_id) -> dict[int, int]:
    """{resource_type_id: capacity}, e.g. lifts 3, rack 1, mechanics 3."""
    rows = conn.execute(
        """SELECT id, capacity 
        FROM resource_types 
        WHERE shop_id = ?""", (shop_id,)
    ).fetchall()

    if not rows:
        raise ValueError(f"shop {shop_id} has no resource types configured")

    return {r["id"]: r["capacity"] for r in rows}


def opening_hours(conn, shop_id, day: date) -> tuple[datetime, datetime] | None:
    """(opens, closes) as datetimes on `day`, or None if the shop is closed that day."""
    row = conn.execute(
        "SELECT opens, closes FROM shop_hours WHERE shop_id = ? AND weekday = ?",
        (shop_id, day.weekday()),  # both use 0 = Monday
    ).fetchone()
    if row is None:
        return None
    # Timezone-aware, like clock.now()/from_db(): naive and aware datetimes are never equal,
    # so a naive time would silently miss every day_usage key and everything would "fit".
    return (datetime.combine(day, time.fromisoformat(row["opens"]), tzinfo=clock.SHOP_TZ),
            datetime.combine(day, time.fromisoformat(row["closes"]), tzinfo=clock.SHOP_TZ))


def day_usage(conn, shop_id, day: date, exclude_booking_id: int | None = None) -> dict[tuple[int, datetime], int]:
    """How many of each resource are in use in each 30-min cell of `day`.
    Key: (resource_type_id, cell_start). Only pending/confirmed bookings count.
    exclude_booking_id leaves one booking out, so a booking being moved doesn't block itself."""
    day_start = datetime.combine(day, time.min, tzinfo=clock.SHOP_TZ)
    day_end = day_start + timedelta(days=1)
    rows = conn.execute(
        """SELECT ai.start_at, ai.end_at, sr.resource_type_id, sr.quantity
           FROM appointment_items ai
           JOIN appointments a ON a.id = ai.appointment_id
           JOIN service_resources sr ON sr.service_id = ai.service_id
           WHERE a.shop_id = ? AND a.status IN ('pending', 'confirmed')
             AND ai.start_at < ? AND ai.end_at > ?  -- block overlaps the day
             AND (? IS NULL OR a.id != ?)""",
        (shop_id, clock.to_db(day_end), clock.to_db(day_start), exclude_booking_id, exclude_booking_id),
    ).fetchall()

    usage: dict[tuple[int, datetime], int] = {}
    for r in rows:
        start, end = clock.from_db(r["start_at"]), clock.from_db(r["end_at"])
        # Round the start down to its cell (:00 or :30), then count every cell the block touches,
        # including a partly used last cell (a 9:00-9:45 block holds the 9:30 cell too).
        cell = start.replace(minute=start.minute // 30 * 30, second=0, microsecond=0)
        while cell < end:
            key = (r["resource_type_id"], cell)
            usage[key] = usage.get(key, 0) + r["quantity"]
            cell += GRID
    return usage


def fits(usage, cap, needs: dict[int, int], start: datetime, end: datetime) -> bool:
    """True if, for every cell in [start, end) and every resource the service needs,
    usage + need <= capacity."""
    cell = start.replace(minute=start.minute // 30 * 30, second=0, microsecond=0)
    while cell < end:
        for rid, qty in needs.items():
            in_use = usage.get((rid, cell), 0)
            if in_use + qty > cap[rid]:
                return False

        cell += GRID
    return True


def _round_up(t: datetime) -> datetime:
    """Next grid time at or after t: 9:45 -> 10:00, 10:00 -> 10:00."""
    cell = t.replace(minute=t.minute // 30 * 30, second=0, microsecond=0)
    return cell if cell == t else cell + GRID


def place(day_open, day_close, drop_off: datetime, services, usage, cap) -> TimeOption | None:
    """Greedy: put each service at the earliest grid time >= previous block's end that fits.
    None if a gap would exceed MAX_GAP or a block would end after closing."""
    time_blocks = []
    for service in services:
        length = timedelta(minutes=service["minutes"])
        if not time_blocks:
            start = drop_off
            if start + length > day_close or not fits(usage, cap, service["needs"], start, start + length):
                return None
        else:
            prev_end = time_blocks[-1].end
            start = _round_up(prev_end)
            while not fits(usage, cap, service["needs"], start, start + length):
                start += GRID
                if start - prev_end > MAX_GAP or start + length > day_close:
                    return None
            if start + length > day_close:
                return None
        time_blocks.append(Block(service["id"], start, start + length))
    return TimeOption(time_blocks)


def find_options(conn, shop_id, codes, from_day: date, limit: int = 5,
                 exclude_booking_id: int | None = None) -> list[TimeOption]:
    """Up to `limit` options, earliest pickup first, from max(from_day, now + MIN_LEAD)
    up to now + MAX_AHEAD. Each option is on a single day. If two drop-offs give the same
    pickup, the later drop-off is kept (the car waits less)."""
    services = load_services(conn, shop_id, codes)
    cap = capacity(conn, shop_id)
    now = clock.now()
    earliest = _round_up(now + MIN_LEAD)
    last_day = (now + MAX_AHEAD).date()

    best: dict[datetime, TimeOption] = {}
    day = max(from_day, earliest.date())
    while day <= last_day:
        hours = opening_hours(conn, shop_id, day)
        if hours is not None:
            opens, closes = hours
            usage = day_usage(conn, shop_id, day, exclude_booking_id)
            drop_off = max(opens, earliest)
            while drop_off < closes:
                option = place(opens, closes, drop_off, services, usage, cap)
                if option is not None:
                    best[option.pickup] = option  # a later drop-off overwrites an earlier tie
                drop_off += GRID
            if len(best) >= limit:
                break  # whole day checked; later days can only give later pickups
        day += timedelta(days=1)

    return [best[p] for p in sorted(best)][:limit]