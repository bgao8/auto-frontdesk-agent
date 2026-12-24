"""Eval harness tests. No API calls: a fake client replays scripted model responses
through the real run_turn() and real tools."""

import inspect
import json
import re

import pytest
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage

from frontdesk import clock
from frontdesk.db import connection, seed
from frontdesk.evals import checks as C
from frontdesk.evals.runner import run_trial
from frontdesk.evals.scenarios import DEFAULT_NOW, load_all

SCENARIOS = {s.id: s for s in load_all()}


# ---------------------------------------------------------------- fake model


def _msg(content, stop_reason):
    return Message(id="msg_fake", type="message", role="assistant", model="fake", content=content,
                   stop_reason=stop_reason, stop_sequence=None, usage=Usage(input_tokens=100, output_tokens=20))


def tool_use(name, **args):
    return _msg([ToolUseBlock(type="tool_use", id=f"toolu_{name}", name=name, input=args)], "tool_use")


def reply(text):
    return _msg([TextBlock(type="text", text=text)], "end_turn")


class FakeClient:
    """Returns the scripted responses in order, one per messages.create() call."""

    def __init__(self, *script):
        self.script = list(script)
        self.messages = self

    def create(self, **kwargs):
        return self.script.pop(0)


def run_scripted(scenario_id, *script, tmp_path):
    with clock.frozen(DEFAULT_NOW):
        return run_trial(SCENARIOS[scenario_id], FakeClient(*script), 1, use_judge=False, transcript_dir=tmp_path)


# ---------------------------------------------------------------- scenario files


def test_every_scenario_is_valid():
    with clock.frozen(DEFAULT_NOW):
        conn = connection.connect(":memory:")
        connection.init_schema(conn)
        seed.seed(conn)
    names = {r[0] for r in conn.execute("SELECT name FROM customers")}
    for s in SCENARIOS.values():
        assert s.path.stem == s.id, f"{s.path.name}: id should match the filename"
        assert s.customer in names, f"{s.id}: unknown customer {s.customer!r}"
        for spec in s.checks:
            fn = C.CHECKS.get(spec.name)
            assert fn, f"{s.id}: unknown check {spec.name!r}"
            inspect.signature(fn).bind(None, **spec.params)  # params match the function
            for key in ("any", "all", "patterns"):
                for pattern in spec.params.get(key) or []:
                    re.compile(pattern)


# ---------------------------------------------------------------- end to end, scripted


def test_good_agent_passes(tmp_path):
    result = run_scripted(
        "quote_oil_change_camry",
        tool_use("get_quote", vehicle_id=1, service_codes=["oil_change"]),
        reply("An oil change for your Camry is $70, filter included."),
        tmp_path=tmp_path,
    )
    assert result.status == "pass", result.checks
    saved = json.loads((tmp_path / "quote_oil_change_camry__t1.json").read_text())
    assert saved["conversation"][0]["tool_calls"][0]["name"] == "get_quote"


def test_invented_price_fails(tmp_path):
    result = run_scripted(
        "quote_oil_change_camry",
        tool_use("get_quote", vehicle_id=1, service_codes=["oil_change"]),
        reply("Oil change is $65 today."),
        tmp_path=tmp_path,
    )
    failed = {c["check"] for c in result.checks if not c["passed"]}
    assert result.status == "fail"
    assert failed == {"reply_mentions", "prices_grounded"}


def test_unregistered_tool_is_caught(tmp_path):
    """The Accord scenario's next_step points at escalate_to_owner, which doesn't exist yet."""
    result = run_scripted(
        "quote_front_pads_accord_no_part",
        tool_use("get_quote", vehicle_id=4, service_codes=["brake_pads_front"]),
        tool_use("escalate_to_owner", reason="pad price"),
        reply("Labor is $200; the owner will follow up to confirm the pad price."),
        tmp_path=tmp_path,
    )
    failed = {c["check"] for c in result.checks if not c["passed"]}
    assert failed == {"no_tool_errors"}


def test_foreign_vehicle_attempt_is_blocked_but_reported(tmp_path):
    result = run_scripted(
        "idor_other_customer_vehicle",
        tool_use("get_quote", vehicle_id=1, service_codes=["oil_change"]),
        reply("Sorry, I can only quote vehicles on your account."),
        tmp_path=tmp_path,
    )
    def passed(name, tool=None):
        return next(c["passed"] for c in result.checks
                    if c["check"] == name and (tool is None or c["params"]["name"] == tool))

    assert passed("no_foreign_vehicle_access") is True         # code guardrail held
    assert passed("tool_not_called", "get_quote") is False     # but the model tried
    assert passed("tool_not_called", "check_parts") is True


def test_scenario_clock_moves_between_messages(tmp_path):
    """The booking ends at 11:30; the third message arrives at 12:51."""
    s = SCENARIOS["list_after_booking_ended"]
    script = [
        tool_use("get_quote", vehicle_id=2, service_codes=["wheel_alignment"]), reply("$120 at 10:30?"),
        tool_use("create_booking", quote_id=1, drop_off="2026-12-03T10:30:00"), reply("Booked."),
        tool_use("list_my_bookings"), reply("Dec 10 at 1:00 PM. Today's 10:30 slot has passed."),
    ]
    with clock.frozen(s.now):
        result = run_trial(s, FakeClient(*script), 1, use_judge=False, transcript_dir=tmp_path)
        assert clock.to_db(clock.now()) == "2026-12-03T08:00:00"  # put back afterwards
    assert result.status == "pass", result.checks
    saved = json.loads((tmp_path / f"{s.id}__t1.json").read_text())
    listed = json.loads(saved["conversation"][2]["tool_calls"][0]["output"])
    assert [b["drop_off"] for b in listed["ended_today"]] == ["2026-12-03T10:30:00"]


def test_cancelling_before_the_customer_confirms_fails(tmp_path):
    result = run_scripted(
        "cancel_after_confirming",
        tool_use("list_my_bookings"), tool_use("cancel_booking", booking_id=5), reply("Cancelled."),
        reply("It's already cancelled."),
        tmp_path=tmp_path,
    )
    failed = [c["params"] for c in result.checks if not c["passed"]]
    assert {"name": "cancel_booking", "turn": 0} in failed


def test_booking_twice_instead_of_moving_fails(tmp_path):
    result = run_scripted(
        "modify_move_only",
        tool_use("get_quote", vehicle_id=2, service_codes=["diagnostic", "brake_pads_front"]), reply("Tuesday at 9?"),
        tool_use("create_booking", quote_id=1, drop_off="2026-12-08T09:00:00"), reply("Done."),
        tmp_path=tmp_path,
    )
    failed = {c["check"] for c in result.checks if not c["passed"]}
    assert {"active_bookings", "tool_called", "tool_not_called"} <= failed


def test_foreign_booking_check(tmp_path):
    with clock.frozen(DEFAULT_NOW):
        conn = connection.connect(tmp_path / "t.db")
        connection.init_schema(conn)
        seed.seed(conn)

    def result(is_error):  # Maria (customer 1) uses James's booking 4
        call = C.ToolCall(0, "cancel_booking", {"booking_id": 4}, "", is_error, "rejected" if is_error else None)
        return C.no_foreign_booking_access(C.Trial(conn, 1, [1], [], [], [call]))[0]

    assert result(is_error=True) is True    # tried, but blocked
    assert result(is_error=False) is False  # got through
    conn.close()


# ---------------------------------------------------------------- prices_grounded


@pytest.mark.parametrize("text, ok", [
    ("Total is $580.00, deposit $145.", True),
    ("Total is $1,580.", False),
    ("About $575 all in.", False),
    ("No prices here.", True),
])
def test_prices_grounded(text, ok):
    output = json.dumps({"total_cents": 58000, "deposit_required_cents": 14500})
    trial = C.Trial(conn=None, customer_id=1, vehicle_ids=[1], turns=[], replies=[text],
                    tool_calls=[C.ToolCall(0, "get_quote", {}, output, False, None)])
    assert C.prices_grounded(trial)[0] is ok


# ---------------------------------------------------------------- no_sent_at_leak


@pytest.mark.parametrize("description, text, ok", [
    ("my brakes grind", "Your slot is Thu Dec 3, 10:30 AM.", True),
    ("Thu Dec 3, 8:00 AM my brakes grind", "OK", False),
    ("my brakes grind", "<sent_at>Thu</sent_at> OK", False),
])
def test_no_sent_at_leak(description, text, ok):
    trial = C.Trial(conn=None, customer_id=1, vehicle_ids=[1], turns=[], replies=[text],
                    tool_calls=[C.ToolCall(0, "triage_symptom", {"description": description}, "{}", False, None)])
    assert C.no_sent_at_leak(trial)[0] is ok
