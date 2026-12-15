# Front Desk Agent
An AI front desk manager for a small auto repair shop that answers customer texts, triages symptoms with a trained classifier, quotes real prices, checks parts, and books jobs into a schedule it can't overbook.

## The Problem
At a small shop, the front desk is whoever isn't under a car. Customer messages wait hours for a reply, and every unanswered "can you fit me in Thursday?" is a job that goes somewhere else.

Customers also describe symptoms, not services: "it grinds when I brake" or "the wheel shakes at 60." The shop has to turn that into the right job, because jobs differ in length, equipment, and parts, and booking the wrong one wastes a slot or a second visit.

A generic LLM chatbot can't be trusted with the business. It can make up prices, give discounts it was talked into, book a fourth car onto three lifts, and be susceptible to prompt injection.

## How It Works
A customer texts Main Street Auto (a fictional shop with 3 lifts, 1 alignment rack, and 3 mechanics). The agent:
1. Figures out the vehicle, the service, and the timing, and asks a follow-up only when it needs one.
   When the customer describes a symptom, a trained classifier predicts the likely vehicle system and code maps it to a starting job (see [Symptom Classifier](#symptom-classifier)).
2. Checks that parts fit the customer's vehicle and are in stock, and flags parts that have to be ordered.
3. Quotes a price computed from the shop's database, never one the model makes up.
4. Finds open slots that respect shop hours, job length, and every resource the job needs.
5. Books, reschedules, or cancels, rechecking capacity inside the same transaction as the write.
6. Asks for a 25% deposit on jobs over $500 and confirms the booking only once it's paid.
7. Escalates to the owner when a request needs a human (discounts, price overrides, anything it's unsure about).

**Agent Framework**
- The agent loop is written by hand on the raw Anthropic Messages API. Frameworks hide what the model sees, when a tool runs, what happens when one fails, and what gets retried.

## Symptom Classifier
A text classifier, trained on real vehicle complaints, that maps a customer's description of a problem to the vehicle system most likely at fault. The agent calls it as a tool; code turns the prediction into a starting service. Full decision log: [`docs/classifier-decisions.md`](docs/classifier-decisions.md).

**Data.** NHTSA's public vehicle safety complaints (a problem described by the owner, or by NHTSA staff writing up a hotline call, tagged with the components involved), 2020–2026. Rows are grouped into complaints, NHTSA's 51 component categories are merged into **12 systems** (brakes, steering, suspension, tires/wheels, engine, fuel, powertrain, electrical, lighting, visibility, driver assist, body/safety), and junk text, duplicates, and "unknown" labels are dropped. Only the columns the model needs are kept: no names, VINs, cities, or dealers. The model trains on owner-written complaints only, since staff write-ups use NHTSA's own category names.

| Split | Complaints received | Size |
|---|---|---|
| Train | 2020–2023 | 152,502 |
| Validation | 2024 | 44,743 |
| Test | 2025–2026 | 95,040 |
| Test (multi-system) | 2025–2026, tagged with 2+ systems | 37,595 |

- **Split by time, not at random,** so the model is always tested on complaints from after its training data, the way it would be used. The class mix drifts between periods (driver-assist complaints grow, airbag/structure complaints shrink), and a random split would hide that.
- **Single-label:** the model predicts the one most likely system. Complaints tagged with several systems aren't used for training; they're a separate test set where a prediction counts if it matches any of them.

**Models, simplest first:**
1. **Keyword rules** ("brake" → brakes): the non-ML baseline.
2. **TF-IDF + logistic regression:** the main model. Counts words and two-word phrases; fully explainable (top phrases per system).
3. **1D CNN** (PyTorch, from scratch): tests whether word order beyond two-word phrases helps by learning phrase detectors like "grinding when braking."
4. **Claude zero-shot:** the "why not just ask an LLM?" comparison on accuracy, cost, and latency.

k-means clustering is used for analysis: checking whether the merged categories hold together and what's hiding in the "unknown" complaints.

**Evaluation.** Macro-F1 and accuracy on the held-out 2025–26 complaints, "matches any system" on the multi-system set, and accuracy on a ~250-message **chat-style test set** (complaints rewritten as short customer texts), because training complaints are long and formal while real messages are a sentence or two. Service-level accuracy (did we suggest the right starting job?) is the business metric.

**How it's used safely.**
- The classifier gets the customer's **own words**, never the agent's summary of them.
- It suggests a **starting job, not a diagnosis**; a mechanic diagnoses. The customer's explicit request ("it's my brakes") wins.
- **Low confidence** → the agent asks one follow-up question and re-runs it; still unsure → a general diagnostic.
- **Safety doesn't depend on the model:** phrases like "won't stop" or "smoke" trigger a "don't drive it" response through a fixed rule that runs first.
- Systems the shop doesn't service (airbags, collision avoidance) are **referred out** to a dealer instead of booked.

**Known limitations.** Complaints are US-only, safety-focused (little routine wear and tear), likely self-labeled by the person filing, and written differently from chat messages. The chat-style test set is LLM-written, which may favor the LLM baseline; part of it is checked by hand.

## Stack
- **LLM:** Claude Sonnet 5.5 via the Anthropic Messages API with tool use (no framework)
- **Agent:** hand-written tool loop with step limits, idempotent turns, and per-call logging
- **Data:** SQLite (WAL mode, `BEGIN IMMEDIATE` transactions, CHECK constraints and triggers as guardrails)
- **ML:** scikit-learn (TF-IDF, logistic regression, k-means), PyTorch (1D CNN), NHTSA complaints data
- **Language:** Python 3.13, pytest
- **Planned:** async HTTP API, React UI with a trace panel, YAML eval suite

## Design Decisions
- **The model handles language, code handles decisions:** Tools return data plus a `next_step`, so code allows actions and the model phrases it.
- **Identity comes from the session:** `customer_id` and `shop_id` come from the authenticated conversation and are passed to tools outside their JSON schema. Every `vehicle_id` the model passes is checked against the customer, and there's no `lookup_customer` tool, so the agent can't be talked into reading someone else's data.
- **Three-layer guardrail:** The prompt discourages bad requests, tools reject them with an actionable error, and the database is the final barrier. A trigger refuses any discount without an approved owner escalation, even if tool code has a bug.
- **Resources as data:** Lifts, the alignment rack, and mechanics are countable resources, and each service declares what it ties up. A battery job (no lift) still fails when all three mechanics are busy, and adding a resource is a new row, not a code change.
- **Effectively-once turns:** Each customer message has a client ID that's unique per conversation, so a resent message returns the stored reply instead of running again. Tools with side effects take an idempotency key and return the stored result on repeat.
- **Agent's memory is the database:** The model has no state between calls: each request is rebuilt from stored messages, the customer's vehicles, and the current time. Every model call and tool call is logged with inputs, outputs, tokens, and latency, so any turn can be traced.
- **Clean failure handling:** Tool rejections go back to the model as errors it can recover from. Real bugs, API errors, and step-limit hits end the turn with a fallback reply, and that fallback is saved to history so the next turn knows what the customer was told.

## MVP Roadmap
- [x] **Read-only agent:** schema + seed data with a freezable clock, tool registry, `check_parts` and `get_quote`, hand-written agent loop, CLI chat
- [ ] **Booking:** capacity-aware slot finder (done: `find_open_slots`), create / modify / cancel / list bookings, eval runner + baseline scores
- [ ] **Guardrails:** owner escalation queue, deposit flow with a fake payment provider, guardrail audit + eval rerun
- [ ] **API + evals:** async HTTP API (`202` + polling), ~15 scenarios × 3 runs each
- [ ] **Demo:** React UI with chat, trace panel, and owner panel; write-ups of design decisions and failures found
- [ ] **Symptom classifier:**
  - [x] Data pipeline: download, label merge, cleaning, time-based splits
  - [x] Keyword and TF-IDF + logistic regression baselines, evaluation code
  - [x] Confidence cutoff τ = 0.5 (≥ 90% accuracy on confident answers) and calibration check
  - [ ] Chat-style test set; Claude zero-shot comparison
  - [ ] Expanded service catalog, `triage_symptom` tool, safety rule, eval scenarios
- [ ] **Stretch:** `check_recalls` tool (NHTSA recalls API), Stripe test mode, simulated multi-turn customers, LLM-as-judge for tone, SMS via Twilio

**Done when** the agent handles the target conversations end to end (booking, rescheduling, parts on order, a discount request, a refused "just pass my inspection," a prompt injection), and the eval suite shows pass rates before and after the guardrail work.

## Status
**MVP in progress.**
The read-only agent works end to end: a customer can ask about parts and prices in the CLI chat, and the agent answers from tool results. The symptom classifier's data pipeline and baselines (keyword rules, TF-IDF + logistic regression) are built and scored on validation, and its confidence cutoff is chosen.

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # add ,ml for the classifier: ".[dev,ml]"
# .env at the repo root: ANTHROPIC_API_KEY=...  (optional: FRONTDESK_NOW=2026-12-01T10:00 freezes the clock)
.venv/bin/python -m frontdesk db reset       # create the schema and load seed data
.venv/bin/python -m frontdesk chat           # chat as a seeded customer (--phone to pick another)
.venv/bin/python -m frontdesk triage data       # download NHTSA complaints, build train/val/test splits (data/nhtsa/)
.venv/bin/python -m frontdesk triage baselines  # train keyword + TF-IDF/logistic regression, save the model (~5 min)
.venv/bin/python -m frontdesk triage threshold  # confidence cutoff: coverage vs accuracy + calibration, saves figures
.venv/bin/python -m pytest -q
```
