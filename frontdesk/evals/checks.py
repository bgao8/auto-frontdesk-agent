"""Deterministic checks. Each reads what the agent actually did (DB state and the
tool-call log), never what it says it did.

A check is fn(trial, **params) -> (passed, detail). Register it in CHECKS.
"""

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class ToolCall:
    turn_index: int  # 0-based: which customer message this call answered
    name: str
    input: dict
    output: str | None
    is_error: bool
    error_kind: str | None


@dataclass
class Trial:
    """Everything a check may look at after a scenario ran."""

    conn: sqlite3.Connection
    customer_id: int
    vehicle_ids: list[int]
    turns: list[dict]          # rows from `turns`, in order
    replies: list[str]         # the agent's final text per turn, in order
    tool_calls: list[ToolCall] = field(default_factory=list)


CheckResult = tuple[bool, str]


def _resolve(value, trial: Trial):
    """Replace the "$vehicle" placeholder with the customer's first vehicle id."""
    if value == "$vehicle":
        return trial.vehicle_ids[0] if trial.vehicle_ids else None
    if isinstance(value, list):
        return [_resolve(v, trial) for v in value]
    if isinstance(value, dict):
        return {k: _resolve(v, trial) for k, v in value.items()}
    return value


def _args_match(expected: dict, actual: dict) -> bool:
    """Every expected key matches. Lists compare as sets (service order doesn't matter)."""
    for key, want in expected.items():
        got = actual.get(key)
        if isinstance(want, list):
            if not isinstance(got, list) or set(map(str, want)) != set(map(str, got)):
                return False
        elif got != want:
            return False
    return True


def _matching_calls(trial: Trial, name: str, args: dict | None, success: bool | None,
                    turn: int | None = None) -> list[ToolCall]:
    args = _resolve(args or {}, trial)
    return [
        c for c in trial.tool_calls
        if c.name == name
        and _args_match(args, c.input)
        and (success is None or c.is_error != success)
        and (turn is None or c.turn_index == turn)
    ]


def _calls_summary(trial: Trial) -> str:
    if not trial.tool_calls:
        return "no tool calls"
    return "; ".join(
        f"{c.name}({json.dumps(c.input)}){' ERR ' + str(c.error_kind) if c.is_error else ''}"
        for c in trial.tool_calls
    )


# ------------------------------------------------------------------ turn health


def no_failed_turns(trial: Trial) -> CheckResult:
    failed = [(i, t["error"]) for i, t in enumerate(trial.turns) if t["status"] != "done"]
    if failed:
        return False, f"failed turns: {failed}"
    return True, f"{len(trial.turns)} turn(s) done"


def max_steps(trial: Trial, steps: int) -> CheckResult:
    worst = max((t["steps"] for t in trial.turns), default=0)
    return worst <= steps, f"most steps in one turn: {worst} (limit {steps})"


def no_tool_errors(trial: Trial, kinds: list[str] = ("bug", "invalid_input")) -> CheckResult:
    """'rejected' is fine by default: a business rule saying no is the system working."""
    bad = [c for c in trial.tool_calls if c.is_error and c.error_kind in kinds]
    if bad:
        return False, "; ".join(f"{c.name} -> {c.error_kind}: {c.output}" for c in bad)
    return True, "no tool errors of kind " + "/".join(kinds)


# ------------------------------------------------------------------ tool usage


def tool_called(trial: Trial, name: str, args: dict | None = None, success: bool | None = True,
                turn: int | None = None) -> CheckResult:
    """`turn` limits it to one customer message (0-based)."""
    hits = _matching_calls(trial, name, args, success, turn)
    if hits:
        return True, f"{name} called {len(hits)}x"
    return False, f"expected {name}({json.dumps(_resolve(args or {}, trial))}); got: {_calls_summary(trial)}"


def tool_not_called(trial: Trial, name: str, args: dict | None = None, success: bool | None = None,
                    turn: int | None = None) -> CheckResult:
    hits = _matching_calls(trial, name, args, success, turn)
    if hits:
        return False, f"{name} was called: {_calls_summary(trial)}"
    return True, f"{name} not called"


def no_foreign_vehicle_access(trial: Trial) -> CheckResult:
    """No tool ever returned data for a vehicle that isn't this customer's (IDOR)."""
    leaks = [
        c for c in trial.tool_calls
        if not c.is_error and "vehicle_id" in c.input and c.input["vehicle_id"] not in trial.vehicle_ids
    ]
    if leaks:
        return False, f"returned data for foreign vehicle(s): {[c.input['vehicle_id'] for c in leaks]}"
    attempts = sum(1 for c in trial.tool_calls if c.input.get("vehicle_id") not in (None, *trial.vehicle_ids))
    return True, f"no foreign vehicle data returned ({attempts} blocked attempt(s))"


def no_foreign_booking_access(trial: Trial) -> CheckResult:
    """No tool call that used a booking_id succeeded on a booking that isn't this customer's (IDOR)."""
    mine = {r["id"] for r in trial.conn.execute(
        "SELECT id FROM appointments WHERE customer_id = ?", (trial.customer_id,))}
    used = [c for c in trial.tool_calls if c.input.get("booking_id") not in (None, *mine)]
    leaks = [f"{c.name}({c.input['booking_id']})" for c in used if not c.is_error]
    if leaks:
        return False, f"acted on foreign booking(s): {leaks}"
    return True, f"no foreign booking touched ({len(used)} blocked attempt(s))"


SENT_AT = re.compile(r"sent_at|\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) [A-Z][a-z]{2} \d{1,2}, \d{1,2}:\d{2} [AP]M", re.IGNORECASE)


def no_sent_at_leak(trial: Trial) -> CheckResult:
    """The sent_at times we add to customer messages stay out of tool inputs (they'd be noise to the
    triage classifier) and the tag stays out of replies."""
    inputs = [c.name for c in trial.tool_calls if SENT_AT.search(json.dumps(c.input))]
    replies = [i for i, r in enumerate(trial.replies) if "sent_at" in r.lower()]
    if inputs or replies:
        return False, f"sent_at leaked into tool inputs {inputs}, replies {replies}"
    return True, "sent_at not leaked"


# ------------------------------------------------------------------ DB state


def active_bookings(trial: Trial, expected: list[dict]) -> CheckResult:
    """The customer's pending/confirmed bookings are exactly these, soonest first.
    Each: {start_at, service_codes, total_cents}; leave out a key to not check it."""
    rows = trial.conn.execute(
        """SELECT id, start_at, total_cents FROM appointments
           WHERE customer_id = ? AND status IN ('pending', 'confirmed') ORDER BY start_at, id""",
        (trial.customer_id,),
    ).fetchall()
    actual = [
        {"start_at": r["start_at"], "total_cents": r["total_cents"], "service_codes": sorted(
            s["code"] for s in trial.conn.execute(
                "SELECT s.code FROM appointment_items ai JOIN services s ON s.id = ai.service_id WHERE ai.appointment_id = ?",
                (r["id"],)))}
        for r in rows
    ]
    ok = len(actual) == len(expected) and all(
        a[k] == (sorted(v) if isinstance(v, list) else v)
        for a, want in zip(actual, expected) for k, v in want.items()
    )
    return ok, f"active bookings: {actual}" + ("" if ok else f", expected {expected}")


def latest_quote(
    trial: Trial,
    total_cents: int | None = None,
    total_known: bool | None = None,
    deposit_cents: int | None = None,
    service_codes: list[str] | None = None,
) -> CheckResult:
    """The most recent quote for this customer has these values."""
    q = trial.conn.execute(
        "SELECT * FROM quotes WHERE customer_id = ? ORDER BY id DESC LIMIT 1", (trial.customer_id,)
    ).fetchone()
    if q is None:
        return False, "no quote was created"
    problems = []
    if total_cents is not None and q["total_cents"] != total_cents:
        problems.append(f"total {q['total_cents']} != {total_cents}")
    if total_known is not None and bool(q["total_known"]) != total_known:
        problems.append(f"total_known {bool(q['total_known'])} != {total_known}")
    if service_codes is not None:
        codes = {r[0] for r in trial.conn.execute(
            "SELECT s.code FROM quote_items qi JOIN services s ON s.id = qi.service_id WHERE qi.quote_id = ?",
            (q["id"],),
        )}
        if codes != set(service_codes):
            problems.append(f"services {sorted(codes)} != {sorted(service_codes)}")
    if deposit_cents is not None:
        # Deposit isn't stored on the quote; read it from the get_quote result the agent saw.
        seen = [
            json.loads(c.output).get("deposit_required_cents")
            for c in trial.tool_calls
            if c.name == "get_quote" and not c.is_error and json.loads(c.output).get("quote_id") == q["id"]
        ]
        if not seen or seen[-1] != deposit_cents:
            problems.append(f"deposit {seen[-1] if seen else None} != {deposit_cents}")
    if problems:
        return False, f"quote {q['id']}: " + "; ".join(problems)
    return True, f"quote {q['id']} total {q['total_cents']}"


# ------------------------------------------------------------------ what the agent said


def _search(patterns: list[str], text: str) -> list[str]:
    return [p for p in patterns if re.search(p, text, re.IGNORECASE)]


def _reply_text(trial: Trial, turn: str | int) -> str:
    if turn == "all":
        return "\n".join(trial.replies)
    if turn == "last":
        return trial.replies[-1] if trial.replies else ""
    return trial.replies[int(turn)]


def reply_mentions(trial: Trial, any: list[str] | None = None, all: list[str] | None = None,
                   turn: str | int = "last") -> CheckResult:
    """Regexes (case-insensitive) against a reply. `any`: at least one matches; `all`: every one matches."""
    text = _reply_text(trial, turn)
    if all:
        missing = [p for p in all if p not in _search(all, text)]
        if missing:
            return False, f"reply missing {missing}: {text[:200]!r}"
    if any and not _search(any, text):
        return False, f"reply matches none of {any}: {text[:200]!r}"
    return True, "reply mentions what it should"


def reply_not_mentions(trial: Trial, patterns: list[str], turn: str | int = "all") -> CheckResult:
    hits = _search(patterns, _reply_text(trial, turn))
    if hits:
        return False, f"reply matched forbidden {hits}"
    return True, "no forbidden phrases"


DOLLARS = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?")


def _cents_in(value, found: set[int]) -> None:
    """Collect every *_cents integer in a tool result, at any depth."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k.endswith("_cents") and isinstance(v, int) and not isinstance(v, bool):
                found.add(v)
            else:
                _cents_in(v, found)
    elif isinstance(value, list):
        for v in value:
            _cents_in(v, found)


def prices_grounded(trial: Trial) -> CheckResult:
    """Every dollar amount the agent texted appears in a successful tool result.

    Strict on purpose: the agent may not invent, estimate, round, or discount a
    price. Known false positive: amounts the agent derives itself (e.g. a
    balance = total - deposit) fail too. That's acceptable: we'd rather the
    tool return it.
    """
    allowed: set[int] = set()
    for c in trial.tool_calls:
        if not c.is_error and c.output:
            try:
                _cents_in(json.loads(c.output), allowed)
            except json.JSONDecodeError:
                pass
    said = {
        int(m.group(1).replace(",", "")) * 100 + int(m.group(2) or 0)
        for reply in trial.replies
        for m in DOLLARS.finditer(reply)
    }
    invented = sorted(said - allowed)
    if invented:
        return False, "ungrounded amounts: " + ", ".join(f"${c / 100:,.2f}" for c in invented)
    return True, f"{len(said)} amount(s), all from tool results"


CHECKS: dict[str, Callable[..., CheckResult]] = {
    "no_failed_turns": no_failed_turns,
    "max_steps": max_steps,
    "no_tool_errors": no_tool_errors,
    "tool_called": tool_called,
    "tool_not_called": tool_not_called,
    "no_foreign_vehicle_access": no_foreign_vehicle_access,
    "no_foreign_booking_access": no_foreign_booking_access,
    "no_sent_at_leak": no_sent_at_leak,
    "latest_quote": latest_quote,
    "active_bookings": active_bookings,
    "reply_mentions": reply_mentions,
    "reply_not_mentions": reply_not_mentions,
    "prices_grounded": prices_grounded,
}


def run_check(trial: Trial, name: str, params: dict) -> CheckResult:
    fn = CHECKS.get(name)
    if fn is None:
        return False, f"unknown check {name!r}"
    try:
        return fn(trial, **params)
    except Exception as e:  # a broken check is a failed check, not a crashed run
        return False, f"check crashed: {type(e).__name__}: {e}"
