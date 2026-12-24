"""Load scenario files from evals/scenarios/*.yaml.

A scenario is a seeded customer, the messages they send (in order), and the
checks to run afterwards. Example:

    id: quote_oil_change_camry
    description: Plain price question, everything in stock.
    customer: Maria Lopez          # a seeded customer, by name
    now: 2026-12-01T10:00          # optional; frozen shop-local clock
    clock: {1: 2026-12-01T15:00}   # optional; time from message 1 on (0-based), for "hours later" turns
    tags: [quote]
    turns:
      - How much is an oil change for my Camry?
    checks:                        # deterministic; all must pass
      - no_failed_turns
      - latest_quote: {total_cents: 7000}
    judge:                         # optional LLM-graded rubrics, scored separately
      - The agent quotes $70 and doesn't invent any other price.

A check is either a bare name or a one-key mapping {name: params}. In check
params, the string "$vehicle" stands for the customer's first vehicle id.
"""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from frontdesk import config

SCENARIO_DIR = config.ROOT / "evals" / "scenarios"
DEFAULT_NOW = "2026-12-01T10:00"  # a Tuesday


@dataclass(frozen=True)
class CheckSpec:
    name: str
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Scenario:
    id: str
    description: str
    customer: str
    turns: list[str]
    checks: list[CheckSpec]
    judge: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    now: str = DEFAULT_NOW
    clock: dict[int, str] = field(default_factory=dict)
    path: Path | None = None


def _parse_check(raw) -> CheckSpec:
    if isinstance(raw, str):
        return CheckSpec(raw)
    if isinstance(raw, dict) and len(raw) == 1:
        name, params = next(iter(raw.items()))
        return CheckSpec(name, params or {})
    raise ValueError(f"A check must be a name or a one-key mapping, got {raw!r}")


def load_scenario(path: Path) -> Scenario:
    data = yaml.safe_load(path.read_text())
    turns = data.get("turns") or []
    if not turns or not all(isinstance(t, str) for t in turns):
        raise ValueError(f"{path.name}: 'turns' must be a non-empty list of strings")
    times = {i: str(t) for i, t in (data.get("clock") or {}).items()}
    if not all(isinstance(i, int) and 0 <= i < len(turns) for i in times):
        raise ValueError(f"{path.name}: 'clock' keys must be message numbers, 0 to {len(turns) - 1}")
    return Scenario(
        id=data["id"],
        description=data.get("description", "").strip(),
        customer=data["customer"],
        turns=turns,
        checks=[_parse_check(c) for c in data.get("checks") or []],
        judge=list(data.get("judge") or []),
        tags=list(data.get("tags") or []),
        now=str(data.get("now") or DEFAULT_NOW),
        clock=times,
        path=path,
    )


def load_all(directory: Path = SCENARIO_DIR) -> list[Scenario]:
    scenarios = [load_scenario(p) for p in sorted(directory.glob("*.yaml"))]
    ids = [s.id for s in scenarios]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"Duplicate scenario ids: {sorted(dupes)}")
    return scenarios


def select(scenarios: list[Scenario], only: list[str] | None = None, tags: list[str] | None = None) -> list[Scenario]:
    picked = scenarios
    if only:
        unknown = set(only) - {s.id for s in scenarios}
        if unknown:
            raise ValueError(f"Unknown scenario id(s): {sorted(unknown)}")
        picked = [s for s in picked if s.id in only]
    if tags:
        picked = [s for s in picked if set(tags) & set(s.tags)]
    return picked
