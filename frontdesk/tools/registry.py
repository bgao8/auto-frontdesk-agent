import json
import logging
import time
from dataclasses import dataclass
from typing import Callable

from frontdesk import clock
from frontdesk.tools.check_parts import CHECK_PARTS, check_parts
from frontdesk.tools.create_booking import CREATE_BOOKING, create_booking
from frontdesk.tools.cancel_booking import CANCEL_BOOKING, cancel_booking
from frontdesk.tools.find_open_slots import FIND_OPEN_SLOTS, find_open_slots
from frontdesk.tools.modify_booking import MODIFY_BOOKING, modify_booking
from frontdesk.tools.get_quote import GET_QUOTE, get_quote
from frontdesk.tools.errors import ToolInputError, ToolRejected
from frontdesk.tools.list_my_bookings import LIST_MY_BOOKINGS, list_my_bookings
from frontdesk.tools.modify_booking import MODIFY_BOOKING, modify_booking
from frontdesk.tools.triage_symptom import TRIAGE_SYMPTOM, triage_symptom


logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class Tool:
    schema: dict
    fn: Callable
    side_effects: bool


TOOLS = {
    "check_parts": Tool(CHECK_PARTS, check_parts, side_effects=False),
    "get_quote": Tool(GET_QUOTE, get_quote, side_effects=False),
    "find_open_slots": Tool(FIND_OPEN_SLOTS, find_open_slots, side_effects=False),
    "triage_symptom": Tool(TRIAGE_SYMPTOM, triage_symptom, side_effects=False),
    "create_booking": Tool(CREATE_BOOKING, create_booking, side_effects=True),
    "modify_booking": Tool(MODIFY_BOOKING, modify_booking, side_effects=True),
    "cancel_booking": Tool(CANCEL_BOOKING, cancel_booking, side_effects=True),
    "list_my_bookings": Tool(LIST_MY_BOOKINGS, list_my_bookings, side_effects=False),
}

def tool_schemas() -> list[dict]:
    return [t.schema for t in TOOLS.values()]


@dataclass 
class ToolOutcome:
    content: str
    is_error: bool
    error_kind: str | None


def _log_start(conn, ctx, name: str, args: dict, tool_use_id: str, step: int) -> int | None:
    if ctx.turn_id is None:
        return None

    return conn.execute(
        """
        INSERT INTO tool_calls (turn_id, step, tool_use_id, name, input_json, status, created_at)
        VALUES (?, ?, ?, ?, ?, 'in_progress', ?)
        """,
        (ctx.turn_id, step, tool_use_id, name, json.dumps(args), clock.to_db(clock.now()))
    ).lastrowid

def _log_finish(conn, call_id, outcome: ToolOutcome, latency_ms: int) -> None:
    if call_id is None:
        return 

    conn.execute(
        """
        UPDATE tool_calls
        SET output_json = ?, status = ?, is_error = ?, error_kind = ?, latency_ms = ?, finished_at = ?
        WHERE id = ?
        """,
        (outcome.content, "failed" if outcome.is_error else "succeeded", int(outcome.is_error),
        outcome.error_kind, latency_ms, clock.to_db(clock.now()), call_id),
    )

def execute(conn, ctx, name: str, args: dict, tool_use_id: str, step: int) -> ToolOutcome:
    call_id = _log_start(conn, ctx, name, args, tool_use_id, step)
    started = time.monotonic()

    tool = TOOLS.get(name)
    if tool is None:
        outcome = ToolOutcome(
            content=f"Unknown tool {name!r}. Available: {', '.join(TOOLS)}",
            is_error=True,
            error_kind="invalid_input",
        )

    else:
        try:
            result = tool.fn(conn, ctx, args)
            outcome = ToolOutcome(content=json.dumps(result), is_error=False, error_kind=None)

        except ToolInputError as e:
            outcome = ToolOutcome(content=str(e), is_error=True, error_kind="invalid_input")
        except ToolRejected as e:
            outcome = ToolOutcome(content=str(e), is_error=True, error_kind="rejected")
        except Exception:
            logger.exception("tool %s crashed (tool_use_id=%s)", name, tool_use_id)
            outcome = ToolOutcome(content="Internal error.", is_error=True, error_kind="bug")

    latency_ms = int((time.monotonic() - started) * 1000)
    _log_finish(conn, call_id, outcome, latency_ms)
    return outcome