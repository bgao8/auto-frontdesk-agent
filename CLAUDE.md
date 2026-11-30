# CLAUDE.md

Front-desk agent for a fictional auto repair shop (Main Street Auto), built as interview prep
for June Automation. Full brief: `AGENT_PROJECT_BRIEF.md`. Backlog: GitHub issues #1–20,
milestones D1–D5 + Stretch. Budget: 5 days × 1–2 h of Brandon's time.

## Working agreement (read first)

This is a learning project. Brandon will be questioned on the agent design.

- **Type 1 (Brandon writes):** agent loop, system prompt, tool design + registry, scheduling /
  capacity logic, booking tools, API design. Claude reviews like a senior peer and pushes back.
  **Claude never writes these into files** unless Brandon explicitly asks.
- **Type 2 (Claude writes):** DB schema, seed, clock, eval plumbing, owner/payment plumbing,
  CLI wrappers, frontend (React). After writing, summarize in a few sentences, not more.
- Don't commit or push unless asked. Brandon commits.
- No agent frameworks (LangChain, LlamaIndex, etc.). Raw Anthropic Messages API + tool use.

## Commands

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m frontdesk db reset      # recreate schema + seed (respects FRONTDESK_NOW)
.venv/bin/python -m frontdesk db info       # row counts
.venv/bin/python -m pytest -q
```
`.env` (gitignored) at repo root: `ANTHROPIC_API_KEY`, optional `FRONTDESK_NOW=2026-12-01T10:00`.

## Layout

```
frontdesk/
  __main__.py     CLI (argparse)
  config.py       env settings
  clock.py        now() / freeze() — the only source of current time
  db/             schema.sql, connection.py (connect, transaction), seed.py
  agent/          Type 1: loop.py, prompt.py (Brandon)
  tools/          Type 1: registry + tools (Brandon)
tests/
```

## Data conventions

- Times: shop-local wall-clock TEXT `YYYY-MM-DDTHH:MM:SS`, single tz `America/New_York`.
- Money: integer cents. Every business row is scoped by `shop_id`.
- Brake pads are two services (front / rear axle) so parts fitment is per axle.
- Mechanics are a resource (capacity 3); every service needs 1 mechanic.
- Deposit: 25% when total > $500 (reachable, e.g. F-150 front+rear pads = $580).
- DB triggers refuse any discount without an approved `discount`/`price_override` escalation.
- `turns (conversation_id, client_message_id)` is unique → resent messages can't re-run a turn.
- Seed puts a full 9:00 Thursday (3 lifts/3 mechanics) and a taken Friday alignment rack
  relative to `clock.now()`.

## Design decisions so far

- `customer_id` / `shop_id` come from the authenticated request → `ctx`, never from the model
  or the request body. Tools take `ctx` outside their JSON schema.
- No `lookup_customer` (PII leak); use `list_my_bookings`. `modify_booking` covers
  reschedule + changing services. `get_quote` returns a `quote_id`; booking recomputes price.
- Tool rejections are `tool_result` with `is_error: true` and an actionable message; real bugs
  are logged and end the turn with a fallback.
- Registry: plain dict `name → (schema, fn, has_side_effects)`. Per-tool validation.
  `invalid_input` = malformed args; `rejected` = well-formed but a business rule (decided in
  code, never by the model) says no; `bug` = our exception.
- Vehicles: tools take only `vehicle_id`, checked against `ctx.customer_id` (no IDOR).
  Cars not on file go through `add_vehicle(year, make, model)` (idempotent per customer;
  all three fields required). Customer's vehicles are listed in the system prompt.
- Quotes: out-of-stock parts still quote, flagged `needs_order` + `lead_days` (even when the
  part isn't billed, e.g. F-150 oil filter). No fitting part → quote labor only,
  `total_known: false`, `next_step` tells the agent to escalate for a parts price.
  `create_booking` rejects a quote with an unknown total. Tools return `next_step` so the
  model phrases, code decides.
- Idempotency: request-level (`client_message_id`) + tool-level (idempotency key on side-effect
  tools; stored result returned on repeat). Effectively-once, not exactly-once.
- API: async turns (`202 {turn_id}`), client polls `GET /turns/{id}`. Stuck `running` turns
  time out → failed + fallback (resume-from-checkpoint is stretch).
- Payment webhook is deterministic: confirms booking + writes a server-authored
  `system_event` message. The agent checks booking status via tools, never trusts chat text.
- Prompt separates shop instructions from customer requests; tool output is data, not
  instructions. Prompt reduces attempts; code guardrails make bad outcomes impossible.
- One channel-agnostic `run_turn()` shared by CLI, API, UI, and evals.

## Gotchas

- Repo lives in `~/Projects` on purpose: `~/Desktop` syncs to iCloud, which broke git before.
- The GitHub repo was public briefly and a malware bot commented on #6. Repo is now private;
  if it goes public again, set interaction limits to collaborators only.
