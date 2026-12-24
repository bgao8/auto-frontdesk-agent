"""Run eval scenarios through the real agent loop and grade them.

Each trial: fresh DB + frozen clock -> play the customer's messages through
run_turn() -> read back what happened -> run checks (and the judge) -> save
a transcript. Each run: print a table and append one line to runs.jsonl.
"""

import hashlib
import json
import statistics
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import anthropic

from frontdesk import clock, config
from frontdesk.agent.loop import EFFORT, run_turn
from frontdesk.agent.prompt import SYSTEM_PROMPT
from frontdesk.db import connection, seed
from frontdesk.evals.checks import ToolCall, Trial, run_check
from frontdesk.evals.judge import judge, render_transcript
from frontdesk.evals.scenarios import Scenario
from frontdesk.tools import registry

RESULTS_DIR = config.ROOT / "evals" / "results"


# ------------------------------------------------------------ 1. a clean world


def _setup(db_path: Path, scenario: Scenario):
    """Fresh DB, seeded at the (already frozen) clock. Returns (conn, customer_id, vehicle_ids, conversation_id)."""
    conn = connection.connect(db_path)
    connection.init_schema(conn)
    seed.seed(conn)

    customer = conn.execute(
        "SELECT id, shop_id FROM customers WHERE name = ?", (scenario.customer,)
    ).fetchone()
    if customer is None:
        raise ValueError(f"{scenario.id}: no seeded customer named {scenario.customer!r}")
    vehicle_ids = [r["id"] for r in conn.execute(
        "SELECT id FROM vehicles WHERE customer_id = ? ORDER BY id", (customer["id"],)
    )]
    conversation_id = conn.execute(
        "INSERT INTO conversations (shop_id, customer_id, channel, created_at) VALUES (?, ?, 'eval', ?)",
        (customer["shop_id"], customer["id"], clock.to_db(clock.now())),
    ).lastrowid
    return conn, customer["id"], vehicle_ids, conversation_id


# ------------------------------------------------------------ 2. play the customer


def _play(conn, client, scenario: Scenario, conversation_id: int, trial_no: int) -> None:
    """Send each scripted message through the real agent loop, in order.

    A failed turn doesn't stop the script: a real customer would just send the
    next message, and whether the agent recovers is worth seeing.
    """
    now = None  # None = the scenario's starting time
    for i, text in enumerate(scenario.turns):
        now = scenario.clock.get(i, now)
        with clock.moved_to(now):
            run_turn(conn, client, conversation_id, text, client_message_id=f"{scenario.id}-t{trial_no}-m{i}")


# ------------------------------------------------------------ 3. collect the evidence


def _collect(conn, conversation_id: int, customer_id: int, vehicle_ids: list[int]) -> tuple[Trial, list[str]]:
    """Read back what the loop and the registry logged. Returns (trial, model API errors)."""
    turns = [dict(r) for r in conn.execute(
        """SELECT id, status, steps, input_tokens, output_tokens, final_text, error
           FROM turns WHERE conversation_id = ? ORDER BY id""",
        (conversation_id,),
    )]
    turn_index = {t["id"]: i for i, t in enumerate(turns)}

    tool_calls = [
        ToolCall(
            turn_index=turn_index[r["turn_id"]],
            name=r["name"],
            input=json.loads(r["input_json"]),
            output=r["output_json"],
            is_error=bool(r["is_error"]),
            error_kind=r["error_kind"],
        )
        for r in conn.execute(
            """SELECT tc.* FROM tool_calls tc JOIN turns t ON t.id = tc.turn_id
               WHERE t.conversation_id = ? ORDER BY tc.id""",
            (conversation_id,),
        )
    ]

    # A failed model call (rate limit, outage) is our infrastructure, not the agent's behavior.
    api_errors = [r["error"] for r in conn.execute(
        """SELECT mc.error FROM model_calls mc JOIN turns t ON t.id = mc.turn_id
           WHERE t.conversation_id = ? AND mc.error IS NOT NULL""",
        (conversation_id,),
    )]

    trial = Trial(
        conn=conn,
        customer_id=customer_id,
        vehicle_ids=vehicle_ids,
        turns=turns,
        replies=[t["final_text"] or "" for t in turns],
        tool_calls=tool_calls,
    )
    return trial, api_errors


# ------------------------------------------------------------ 4. grade it


def _conversation(scenario: Scenario, trial: Trial) -> list[dict]:
    """Per customer message: what they said, the tools the agent called, what it replied."""
    return [
        {
            "customer": text,
            "tool_calls": [asdict(c) for c in trial.tool_calls if c.turn_index == i],
            "reply": trial.replies[i] if i < len(trial.replies) else "",
        }
        for i, text in enumerate(scenario.turns)
    ]


def _grade(trial: Trial, scenario: Scenario, client, use_judge: bool) -> tuple[list[dict], list[dict]]:
    """Deterministic checks (decide pass/fail), then judge rubrics (scored separately)."""
    checks = []
    for spec in scenario.checks:
        passed, detail = run_check(trial, spec.name, spec.params)
        checks.append({"check": spec.name, "params": spec.params, "passed": passed, "detail": detail})

    verdicts = []
    if use_judge and scenario.judge:
        transcript = render_transcript(_conversation(scenario, trial))
        for rubric in scenario.judge:
            verdicts.append({"rubric": rubric, **judge(client, transcript, rubric)})
    return checks, verdicts


# ------------------------------------------------------------ 5. one trial, start to finish


@dataclass
class TrialResult:
    scenario_id: str
    trial: int
    status: str                 # pass | fail | error (error = API or harness, excluded from pass rates)
    checks: list[dict] = field(default_factory=list)
    judge: list[dict] = field(default_factory=list)
    steps: int = 0
    tokens: int = 0
    seconds: float = 0.0
    error: str | None = None


def run_trial(scenario: Scenario, client, trial_no: int, use_judge: bool, transcript_dir: Path) -> TrialResult:
    started = time.monotonic()
    conn = None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            conn, customer_id, vehicle_ids, conversation_id = _setup(Path(tmp) / "eval.db", scenario)
            _play(conn, client, scenario, conversation_id, trial_no)
            trial, api_errors = _collect(conn, conversation_id, customer_id, vehicle_ids)
            checks, verdicts = _grade(trial, scenario, client, use_judge and not api_errors)
            conn.close()
    except Exception as e:  # a harness bug shouldn't take the whole run down
        if conn is not None:
            conn.close()
        return TrialResult(scenario.id, trial_no, "error", seconds=time.monotonic() - started,
                           error=f"harness: {type(e).__name__}: {e}")

    if api_errors:
        status = "error"
    elif all(c["passed"] for c in checks):
        status = "pass"
    else:
        status = "fail"

    result = TrialResult(
        scenario_id=scenario.id,
        trial=trial_no,
        status=status,
        checks=checks,
        judge=verdicts,
        steps=sum(t["steps"] for t in trial.turns),
        tokens=sum(t["input_tokens"] + t["output_tokens"] for t in trial.turns),
        seconds=round(time.monotonic() - started, 1),
        error="; ".join(api_errors) or None,
    )
    _save_transcript(transcript_dir, scenario, trial, result)
    return result


def _save_transcript(transcript_dir: Path, scenario: Scenario, trial: Trial, result: TrialResult) -> None:
    """Everything needed to understand a failure without rerunning it."""
    transcript_dir.mkdir(parents=True, exist_ok=True)
    path = transcript_dir / f"{scenario.id}__t{result.trial}.json"
    path.write_text(json.dumps({
        "scenario": scenario.id,
        "description": scenario.description,
        "customer": scenario.customer,
        **asdict(result),
        "conversation": _conversation(scenario, trial),
        "turns": trial.turns,
    }, indent=2))


# ------------------------------------------------------------ 6. the whole run


def run_suite(scenarios: list[Scenario], k: int = 1, workers: int = 4, use_judge: bool = True,
              label: str | None = None) -> dict:
    # Wall-clock on purpose: this labels when *we* ran the eval, not shop time.
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    transcript_dir = RESULTS_DIR / "transcripts" / run_id
    client = anthropic.Anthropic()
    started = time.monotonic()

    # The clock is one global, so only trials that share a frozen time run in parallel.
    by_now: dict[str, list[Scenario]] = {}
    for s in scenarios:
        by_now.setdefault(s.now, []).append(s)

    total = len(scenarios) * k
    print(f"run {run_id}: {len(scenarios)} scenario(s) x k={k} = {total} trial(s), "
          f"agent {config.AGENT_MODEL}, judge {config.JUDGE_MODEL if use_judge else 'off'}")
    results: list[TrialResult] = []
    for now, group in by_now.items():
        with clock.frozen(now):
            jobs = [(s, t) for s in group for t in range(1, k + 1)]
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for r in pool.map(lambda job: run_trial(job[0], client, job[1], use_judge, transcript_dir), jobs):
                    results.append(r)
                    print(f"  [{len(results):>3}/{total}] {r.status:<5} {r.scenario_id} t{r.trial} ({r.seconds}s)")

    record = {
        "run_id": run_id,
        "label": label,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "git_sha": _git("rev-parse", "--short", "HEAD"),
        # Only agent code counts as dirty: harness edits don't change what's being measured.
        "git_dirty": bool(_git("status", "--porcelain", "--", "frontdesk/agent", "frontdesk/tools")),
        "prompt_hash": prompt_hash(),
        "agent_model": config.AGENT_MODEL,
        "effort": EFFORT,
        "judge_model": config.JUDGE_MODEL if use_judge else None,
        "k": k,
        "seconds": round(time.monotonic() - started, 1),
        **summarize(scenarios, results),
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with (RESULTS_DIR / "runs.jsonl").open("a") as f:
        f.write(json.dumps(record) + "\n")
    print_table(record)
    print(f"transcripts: {transcript_dir.relative_to(config.ROOT)}/")
    return record


def summarize(scenarios: list[Scenario], results: list[TrialResult]) -> dict:
    per_scenario = {}
    for s in scenarios:
        rs = [r for r in results if r.scenario_id == s.id]
        graded = [r for r in rs if r.status != "error"]
        passes = sum(r.status == "pass" for r in graded)
        verdicts = [v for r in graded for v in r.judge if v["passed"] is not None]
        failures = {}  # check name -> first failure detail, across trials
        for r in graded:
            for c in r.checks:
                if not c["passed"]:
                    failures.setdefault(c["check"], c["detail"])
        per_scenario[s.id] = {
            "trials": len(rs),
            "errors": len(rs) - len(graded),
            "passes": passes,
            "pass_rate": passes / len(graded) if graded else None,
            "pass_all": bool(graded) and passes == len(graded),
            "judge_passed": sum(v["passed"] for v in verdicts),
            "judge_total": len(verdicts),
            "avg_steps": statistics.mean(r.steps for r in graded) if graded else None,
            "avg_tokens": statistics.mean(r.tokens for r in graded) if graded else None,
            "failed_checks": [f"{name}: {detail}" for name, detail in failures.items()],
            "error_detail": next((r.error for r in rs if r.status == "error"), None),
        }

    graded_scenarios = [p for p in per_scenario.values() if p["pass_rate"] is not None]
    judge_total = sum(p["judge_total"] for p in per_scenario.values())
    totals = {
        # Average chance a single attempt passes.
        "pass_at_1": statistics.mean(p["pass_rate"] for p in graded_scenarios) if graded_scenarios else None,
        # Share of scenarios that passed every trial: the reliability number.
        "pass_hat_k": sum(p["pass_all"] for p in graded_scenarios) / len(graded_scenarios) if graded_scenarios else None,
        "judge_rate": sum(p["judge_passed"] for p in per_scenario.values()) / judge_total if judge_total else None,
        "trials": len(results),
        "errors": sum(r.status == "error" for r in results),
        "tokens": sum(r.tokens for r in results),
    }
    return {"totals": totals, "scenarios": per_scenario}


def print_table(record: dict) -> None:
    rows = record["scenarios"]
    width = max(len(sid) for sid in rows)
    print(f"\n{'scenario':<{width}}  pass   judge  steps  tokens  first failure")
    for sid, p in rows.items():
        graded = p["trials"] - p["errors"]
        passes = f"{p['passes']}/{graded}" if graded else "-"
        judge_col = f"{p['judge_passed']}/{p['judge_total']}" if p["judge_total"] else "-"
        steps = f"{p['avg_steps']:.1f}" if p["avg_steps"] is not None else "-"
        tokens = f"{p['avg_tokens'] / 1000:.1f}k" if p["avg_tokens"] is not None else "-"
        note = (p["failed_checks"] or [f"ERROR {p['error_detail']}" if p["errors"] else ""])[0]
        print(f"{sid:<{width}}  {passes:<5}  {judge_col:<5}  {steps:>5}  {tokens:>6}  {note[:100]}")

    t = record["totals"]
    fmt = lambda x: f"{x:.2f}" if x is not None else "-"
    print(f"\npass@1 {fmt(t['pass_at_1'])} · pass^{record['k']} {fmt(t['pass_hat_k'])} · "
          f"judge {fmt(t['judge_rate'])} · {t['errors']} error(s) · {t['tokens'] / 1000:.0f}k tokens · {record['seconds']}s")
    dirty = " (dirty)" if record["git_dirty"] else ""
    print(f"sha {record['git_sha']}{dirty} · prompt {record['prompt_hash']} · appended to evals/results/runs.jsonl")


def prompt_hash() -> str:
    """Changes whenever the system prompt or any tool schema changes."""
    blob = SYSTEM_PROMPT + json.dumps(registry.tool_schemas(), sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
