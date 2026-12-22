# Front Desk Agent
An AI front desk manager for a small auto repair shop that answers customer texts, triages symptoms with a trained classifier, quotes real prices, checks parts, and books jobs into a schedule it can't overbook.

## The Problem
At a small shop, the front desk is whoever isn't under a car. Customer messages wait hours for a reply, and every unanswered "can you fit me in Thursday?" is a job that goes somewhere else.

Customers also describe symptoms, not services: "it grinds when I brake" or "the wheel shakes at 60." The shop has to turn that into the right job, because jobs differ in length, equipment, and parts, and booking the wrong one wastes a slot or a second visit.

A generic LLM chatbot can't be trusted with the business. It can make up prices, give discounts it was talked into, book a fourth car onto three lifts, and be susceptible to prompt injection.

## How It Works
A customer texts Zoomies Auto (a fictional shop with 3 lifts, 1 alignment rack, and 3 mechanics). The agent:
1. Figures out the vehicle, the service, and the timing, and asks a follow-up only when it needs one.
   When the customer describes a symptom, a trained classifier predicts the likely vehicle system and code maps it to a starting job (see [Symptom Classifier](#symptom-classifier)).
2. Checks that parts fit the customer's vehicle and are in stock, and flags parts that have to be ordered.
3. Quotes a price computed from the shop's database, never one the model makes up.
4. Finds open slots that respect shop hours, job length, and every resource the job needs.
5. Books the job, rechecking capacity inside the same transaction as the write. (Rescheduling and cancelling aren't built yet.)
6. Asks for a 25% deposit on jobs over $500 and holds the booking as pending. (Taking the payment isn't built yet.)
7. Says the owner will follow up when a request needs a human (discounts, price overrides, anything it's unsure about). (The owner queue isn't built yet.)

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
3. **Claude zero-shot:** the "why not just ask an LLM?" comparison on accuracy, cost, and latency.

Future work: a 1D CNN (does word order beyond two-word phrases help?) and k-means (do the merged categories hold together?).

| Model | Chat-style test (120) | NHTSA test, same 500 | Cost per 1,000 | Time per message |
|---|---|---|---|---|
| Keyword rules | 63.3% | 69.6% | $0 | not timed |
| **TF-IDF + logistic regression** | **77.5%** | **86.4%** | $0 | 0.25 ms |
| Claude zero-shot (Sonnet 5.5) | 77.5% | 85.2% | $1.41 | ~1 s |

The trained model ties the LLM (neither gap is statistically significant). It's kept because its confidence is measured, which drives the follow-up question, and it runs offline for free. On all 70,765 owner-written test complaints it scores 84.1% (macro-F1 0.838).

**Evaluation.** Macro-F1 and accuracy on the held-out 2025–26 complaints, "matches any system" on the multi-system set, and accuracy on a 120-message **chat-style test set** (complaints rewritten as short customer texts), because training complaints are long and formal while real messages are a sentence or two. Service-level accuracy (did we suggest the right starting job?) is the business metric.

**How it's used safely.**
- The classifier gets the customer's **own words**, never the agent's summary of them.
- It suggests a **starting job, not a diagnosis**; a mechanic diagnoses. The customer's explicit request ("it's my brakes") wins.
- **Low confidence** → the agent asks one follow-up question and re-runs it; still unsure → a general diagnostic.
- **Safety doesn't depend on the model:** phrases like "won't stop" or "smoke" trigger a "don't drive it" response through a fixed rule that runs first.
- Systems the shop doesn't service (airbags, collision avoidance) are **referred out** to a dealer instead of booked.

**Known limitations.** Complaints are US-only, safety-focused (little routine wear and tear), likely self-labeled by the person filing, and written differently from chat messages. The chat-style test set is LLM-written, which may favor the LLM baseline; 30 of its 120 labels were checked by hand (27 fit, 2 were wrong, 1 was too vague).

## Stack
- **LLM:** Claude Sonnet 5.5 via the Anthropic Messages API with tool use (no framework)
- **Agent:** hand-written tool loop with step limits, idempotent turns, and per-call logging
- **Data:** SQLite (WAL mode, `BEGIN IMMEDIATE` transactions, CHECK constraints and triggers as guardrails)
- **ML:** scikit-learn (TF-IDF, logistic regression), NHTSA complaints data
- **Web:** FastAPI, React (Vite, React Router)
- **Testing:** pytest, YAML eval scenarios with code checks and an LLM judge
- **Language:** Python 3.13
- **Planned:** trace panel and owner panel in the UI

## Design Decisions
- **The model handles language, code handles decisions:** Tools return data plus a `next_step`, so code allows actions and the model phrases it.
- **Identity comes from the session:** `customer_id` and `shop_id` come from the authenticated conversation and are passed to tools outside their JSON schema. Every `vehicle_id` the model passes is checked against the customer, and there's no `lookup_customer` tool, so the agent can't be talked into reading someone else's data.
- **Three-layer guardrail:** The prompt discourages bad requests, tools reject them with an actionable error, and the database is the final barrier. A trigger refuses any discount without an approved owner escalation, even if tool code has a bug.
- **Resources as data:** Lifts, the alignment rack, and mechanics are countable resources, and each service declares what it ties up. A battery job (no lift) still fails when all three mechanics are busy, and adding a resource is a new row, not a code change.
- **Effectively-once turns:** Each customer message has a client ID that's unique per conversation, so a resent message returns the stored reply instead of running again. `create_booking` books each quote once and returns the existing booking on repeat.
- **Agent's memory is the database:** The model has no state between calls: each request is rebuilt from stored messages, the customer's vehicles, and the current time. Every model call and tool call is logged with inputs, outputs, tokens, and latency, so any turn can be traced.
- **Clean failure handling:** Tool rejections go back to the model as errors it can recover from. Real bugs, API errors, and step-limit hits end the turn with a fallback reply, and that fallback is saved to history so the next turn knows what the customer was told.

## MVP Roadmap
- [x] **Read-only agent:** schema + seed data with a freezable clock, tool registry, `check_parts` and `get_quote`, hand-written agent loop, CLI chat
- [ ] **Booking:**
  - [x] Capacity-aware slot finder (`find_open_slots`), `create_booking`, eval runner + baseline scores
  - [ ] Modify / cancel / list bookings
- [ ] **Guardrails:** owner escalation queue, deposit flow with a fake payment provider, guardrail audit + eval rerun
- [ ] **API + evals:**
  - [x] HTTP API (waits for the whole turn), 20 eval scenarios × 3 runs each
  - [ ] Async turns (`202` + polling)
- [ ] **Demo:**
  - [x] React UI with chat, calendar, and profile pages
  - [ ] Trace panel, owner panel, write-up of failures found
- [ ] **Symptom classifier:**
  - [x] Data pipeline: download, label merge, cleaning, time-based splits
  - [x] Keyword and TF-IDF + logistic regression baselines, evaluation code
  - [x] Confidence cutoff τ = 0.5 (≥ 90% accuracy on confident answers) and calibration check
  - [x] Chat-style test set, scored alongside NHTSA test
  - [x] `triage_symptom` tool with the safety rule, mapped to the existing services
  - [x] Claude zero-shot comparison
  - [x] Triage eval scenarios
  - [ ] Expanded service catalog
- [ ] **Stretch:** `check_recalls` tool (NHTSA recalls API), Stripe test mode, simulated multi-turn customers, LLM-as-judge for tone, SMS via Twilio

**Done when** the agent handles the target conversations end to end (booking, rescheduling, parts on order, a discount request, a refused "just pass my inspection," a prompt injection), and the eval suite shows pass rates before and after the guardrail work.

## Status
**MVP in progress.**
The agent works end to end in the web chat and the CLI: a customer describes a symptom, the trained classifier suggests a starting job, and the agent quotes it, offers open times, and books it. The classifier is scored on held-out NHTSA complaints and the chat-style test set. On the agent evals, 178 of 180 trials pass (20 scenarios × 3, over three runs).

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # add ,ml for the classifier: ".[dev,ml]"
# .env at the repo root: ANTHROPIC_API_KEY=...  (optional: FRONTDESK_NOW=2026-12-01T10:00 freezes the clock)
.venv/bin/python -m frontdesk db reset       # delete frontdesk.db, recreate the schema, load seed data
.venv/bin/python -m frontdesk db info        # row counts per table
.venv/bin/python -m frontdesk chat           # chat as a seeded customer (--phone to pick another)
.venv/bin/python -m frontdesk triage data       # download NHTSA complaints, build train/val/test splits (data/nhtsa/)
.venv/bin/python -m frontdesk triage baselines  # train keyword + TF-IDF/logistic regression, save the model (~5 min)
.venv/bin/python -m frontdesk triage threshold  # confidence cutoff: coverage vs accuracy + calibration, saves figures
.venv/bin/python -m frontdesk triage holdout    # score the model on NHTSA test and the chat-style set
.venv/bin/python -m frontdesk triage zeroshot   # compare with the LLM (uses saved predictions; --rerun calls the API)
.venv/bin/python -m frontdesk eval              # run the agent eval scenarios (calls the API)
.venv/bin/uvicorn frontdesk.api:app --reload    # backend on :8000
cd frontend && npm install && npm run dev       # web UI on :5173 (second terminal)
.venv/bin/python -m pytest -q
```

**Seed data.** `db reset` wipes everything, including conversations and bookings made in the chat, and loads 6 customers, 5 vehicles, the parts catalog, and 5 bookings. The bookings are placed relative to the clock, so the conflicts always fall in the coming week:
- Next Thursday 9:00: all 3 lifts and mechanics are busy.
- Next Thursday 1:00 PM: a multi-service booking (James Chen).
- The Friday after, 10:00–11:00: the only alignment rack is taken.

The web UI acts as Maria Lopez (2020 Camry; set `FRONTDESK_DEMO_PHONE` to pick another customer), and the CLI chat defaults to Tom Reilly (2017 F-150). Set `FRONTDESK_NOW` to get identical seed data on every reset.
