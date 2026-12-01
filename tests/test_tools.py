import json

import pytest

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.tools import registry
from frontdesk.tools.check_parts import CHECK_PARTS, PART_TYPES, check_parts
from frontdesk.tools.context import ToolContext
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.get_quote import GET_QUOTE, SERVICE_CODES, get_quote

FROZEN_NOW = "2026-12-01T10:00"  # a Tuesday


@pytest.fixture
def conn(tmp_path):
    with clock.frozen(FROZEN_NOW):
        db = connection.connect(tmp_path / "test.db")
        connection.init_schema(db)
        seed.seed(db)
        yield db
    db.close()


def ctx_for(conn, name):
    """ToolContext and vehicle id for a seeded customer."""
    row = conn.execute(
        "SELECT c.id AS cid, v.id AS vid FROM customers c LEFT JOIN vehicles v ON v.customer_id = c.id WHERE c.name = ?",
        (name,),
    ).fetchone()
    return ToolContext(shop_id=seed.SHOP_ID, customer_id=row["cid"]), row["vid"]


# ---------------------------------------------------------------- schemas


def test_schemas_are_json_and_match_the_db(conn):
    json.dumps([CHECK_PARTS, GET_QUOTE])
    db_part_types = {r[0] for r in conn.execute("SELECT DISTINCT part_type FROM parts")}
    db_service_codes = {r[0] for r in conn.execute("SELECT code FROM services WHERE active = 1")}
    assert set(PART_TYPES) == db_part_types
    assert set(SERVICE_CODES) == db_service_codes


# ------------------------------------------------------------ check_parts


def test_check_parts_f150_battery_in_stock(conn):
    ctx, vid = ctx_for(conn, "Tom Reilly")
    out = check_parts(conn, ctx, {"vehicle_id": vid, "part_type": "battery"})
    assert out["vehicle"] == "2017 Ford F-150"
    [part] = out["parts"]
    assert (part["sku"], part["price_cents"], part["in_stock"]) == ("BAT-H7", 19000, True)


def test_check_parts_out_of_stock_has_lead_time(conn):
    ctx, vid = ctx_for(conn, "James Chen")
    [part] = check_parts(conn, ctx, {"vehicle_id": vid, "part_type": "battery"})["parts"]
    assert part["in_stock"] is False
    assert part["order_lead_days"] == 2


def test_check_parts_nothing_fits_is_not_an_error(conn):
    ctx, vid = ctx_for(conn, "Sam Ortiz")
    out = check_parts(conn, ctx, {"vehicle_id": vid, "part_type": "brake_pads_front"})
    assert out["parts"] == []
    assert "note" in out


def test_check_parts_rejects_someone_elses_vehicle(conn):
    maria, _ = ctx_for(conn, "Maria Lopez")
    _, toms_vehicle = ctx_for(conn, "Tom Reilly")
    with pytest.raises(ToolRejected):
        check_parts(conn, maria, {"vehicle_id": toms_vehicle, "part_type": "battery"})


@pytest.mark.parametrize("args", [
    {"part_type": "battery"},                                      # missing vehicle_id
    {"vehicle_id": "3", "part_type": "battery"},                   # wrong type
    {"vehicle_id": True, "part_type": "battery"},                  # bool sneaking in as int
    {"vehicle_id": 3, "part_type": "brakes"},                      # not in enum
    {"vehicle_id": 3, "part_type": "battery", "customer_id": 1},   # extra arg
])
def test_check_parts_invalid_input(conn, args):
    ctx, _ = ctx_for(conn, "Tom Reilly")
    with pytest.raises(ToolInputError):
        check_parts(conn, ctx, args)


# -------------------------------------------------------------- get_quote


def test_quote_oil_change_camry(conn):
    ctx, vid = ctx_for(conn, "Maria Lopez")
    out = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"]})
    assert out["total_cents"] == 7000          # filter included, not billed on top
    assert out["total_known"] is True
    assert out["deposit_required_cents"] == 0
    assert out["duration_min"] == 45
    assert "next_step" not in out


def test_quote_f150_both_axles_needs_deposit(conn):
    ctx, vid = ctx_for(conn, "Tom Reilly")
    out = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["brake_pads_front", "brake_pads_rear"]})
    assert out["total_cents"] == 200_00 + 95_00 + 200_00 + 85_00   # $580
    assert out["deposit_required_cents"] == 145_00                 # 25%
    assert out["duration_min"] == 240


def test_quote_is_saved_with_the_same_prices(conn):
    ctx, vid = ctx_for(conn, "Tom Reilly")
    out = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["battery_replacement"]})
    row = conn.execute("SELECT * FROM quotes WHERE id = ?", (out["quote_id"],)).fetchone()
    assert row["customer_id"] == ctx.customer_id
    assert row["total_cents"] == out["total_cents"] == 60_00 + 190_00
    items = conn.execute("SELECT SUM(labor_cents + part_cents) FROM quote_items WHERE quote_id = ?",
                         (out["quote_id"],)).fetchone()[0]
    assert items == row["total_cents"]


def test_quote_part_to_order_gives_ready_date(conn):
    ctx, vid = ctx_for(conn, "Maria Lopez")
    out = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["brake_pads_rear"]})
    assert out["items"][0]["part"]["in_stock"] is False
    assert out["parts_ready_date"] == "2026-12-04"   # Tuesday + 3 days
    assert "next_step" in out


def test_quote_unbilled_part_out_of_stock_is_still_flagged(conn):
    # F-150 oil filter: not billed on top, but there are 0 in stock.
    ctx, vid = ctx_for(conn, "Tom Reilly")
    out = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["oil_change"]})
    assert out["total_cents"] == 7000
    assert out["items"][0]["part"]["in_stock"] is False
    assert out["parts_ready_date"] is not None


def test_quote_billed_part_not_in_catalog_has_unknown_total(conn):
    ctx, vid = ctx_for(conn, "Sam Ortiz")
    out = get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": ["brake_pads_front"]})
    assert out["total_known"] is False
    assert out["total_cents"] == 200_00          # labor only
    assert out["deposit_required_cents"] is None
    assert "escalate_to_owner" in out["next_step"]
    row = conn.execute("SELECT total_known FROM quotes WHERE id = ?", (out["quote_id"],)).fetchone()
    assert row["total_known"] == 0


def test_quote_rejects_someone_elses_vehicle(conn):
    maria, _ = ctx_for(conn, "Maria Lopez")
    _, toms_vehicle = ctx_for(conn, "Tom Reilly")
    with pytest.raises(ToolRejected):
        get_quote(conn, maria, {"vehicle_id": toms_vehicle, "service_codes": ["oil_change"]})


@pytest.mark.parametrize("codes", [[], ["brakes"], ["oil_change", "oil_change"], "oil_change"])
def test_quote_invalid_service_codes(conn, codes):
    ctx, vid = ctx_for(conn, "Tom Reilly")
    with pytest.raises(ToolInputError):
        get_quote(conn, ctx, {"vehicle_id": vid, "service_codes": codes})


# --------------------------------------------------------------- registry


@pytest.fixture
def turn_ctx(conn):
    """A ToolContext for Tom with a real turn, so tool calls get logged."""
    ctx, _ = ctx_for(conn, "Tom Reilly")
    conv = conn.execute(
        "INSERT INTO conversations (shop_id, customer_id, created_at) VALUES (?, ?, ?)",
        (ctx.shop_id, ctx.customer_id, FROZEN_NOW),
    ).lastrowid
    turn = conn.execute(
        "INSERT INTO turns (conversation_id, client_message_id, status, created_at) VALUES (?, 'm1', 'running', ?)",
        (conv, FROZEN_NOW),
    ).lastrowid
    return ToolContext(shop_id=ctx.shop_id, customer_id=ctx.customer_id, turn_id=turn)


@pytest.fixture
def crashing_tool(monkeypatch):
    def boom(conn, ctx, args):
        raise ZeroDivisionError("secret internals")
    monkeypatch.setitem(registry.TOOLS, "boom", registry.Tool({"name": "boom"}, boom, side_effects=False))


def logged_calls(conn):
    return conn.execute("SELECT * FROM tool_calls ORDER BY id").fetchall()


def test_tool_schemas_lists_every_tool():
    names = [s["name"] for s in registry.tool_schemas()]
    assert names == list(registry.TOOLS)
    for name, tool in registry.TOOLS.items():
        assert tool.schema["name"] == name


def test_execute_success_returns_json(conn):
    ctx, vid = ctx_for(conn, "Tom Reilly")
    out = registry.execute(conn, ctx, "check_parts", {"vehicle_id": vid, "part_type": "battery"}, "tu_1", 1)
    assert out.is_error is False and out.error_kind is None
    assert json.loads(out.content)["parts"][0]["sku"] == "BAT-H7"


@pytest.mark.parametrize("name, args, kind", [
    ("check_parts", {"part_type": "battery"}, "invalid_input"),        # tool raised ToolInputError
    ("check_parts", {"vehicle_id": 1, "part_type": "battery"}, "rejected"),  # Maria's car, Tom asking
    ("no_such_tool", {}, "invalid_input"),                             # model invented a tool
])
def test_execute_error_kinds(conn, name, args, kind):
    ctx, _ = ctx_for(conn, "Tom Reilly")
    out = registry.execute(conn, ctx, name, args, "tu_1", 1)
    assert out.is_error is True
    assert out.error_kind == kind
    assert out.content  # an actionable message for the model


def test_execute_bug_hides_internals_from_model(conn, crashing_tool, caplog):
    ctx, _ = ctx_for(conn, "Tom Reilly")
    out = registry.execute(conn, ctx, "boom", {}, "tu_1", 1)
    assert (out.is_error, out.error_kind) == (True, "bug")
    assert "secret internals" not in out.content          # the model never sees it
    assert "secret internals" in caplog.text               # but the log does, with the traceback
    assert "Traceback" in caplog.text


def test_execute_without_turn_logs_nothing(conn):
    ctx, vid = ctx_for(conn, "Tom Reilly")   # turn_id is None
    registry.execute(conn, ctx, "check_parts", {"vehicle_id": vid, "part_type": "battery"}, "tu_1", 1)
    assert logged_calls(conn) == []


def test_execute_logs_success(conn, turn_ctx):
    _, vid = ctx_for(conn, "Tom Reilly")
    args = {"vehicle_id": vid, "part_type": "battery"}
    out = registry.execute(conn, turn_ctx, "check_parts", args, "tu_1", 2)
    [row] = logged_calls(conn)
    assert (row["turn_id"], row["step"], row["tool_use_id"], row["name"]) == (turn_ctx.turn_id, 2, "tu_1", "check_parts")
    assert json.loads(row["input_json"]) == args
    assert row["output_json"] == out.content
    assert (row["status"], row["is_error"], row["error_kind"]) == ("succeeded", 0, None)
    assert row["latency_ms"] is not None and row["finished_at"] is not None


@pytest.mark.parametrize("name, args, kind", [
    ("check_parts", {"part_type": "battery"}, "invalid_input"),
    ("check_parts", {"vehicle_id": 1, "part_type": "battery"}, "rejected"),
    ("no_such_tool", {}, "invalid_input"),
    ("boom", {}, "bug"),
])
def test_execute_logs_failures(conn, turn_ctx, crashing_tool, name, args, kind):
    registry.execute(conn, turn_ctx, name, args, "tu_1", 1)
    [row] = logged_calls(conn)
    assert row["name"] == name
    assert (row["status"], row["is_error"], row["error_kind"]) == ("failed", 1, kind)
    assert row["finished_at"] is not None
