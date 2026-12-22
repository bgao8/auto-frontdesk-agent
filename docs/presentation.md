# Presentation notes

## Model comparison: why not just ask the LLM?

Every model scored on exactly the same messages. Claude zero-shot is Claude Sonnet 5.5 (the model
the agent runs on) at low effort, given a one-line description of each system and no examples.
Source: `results/triage/zeroshot.json`, from `python -m frontdesk triage zeroshot`.

| Model | Chat accuracy (120) | Chat macro-F1 | Right starting job (chat) | NHTSA accuracy (500 sample) | Cost per 1,000 | Time per message |
|---|---:|---:|---:|---:|---:|---:|
| Keyword rules | 63.3% | 0.631 | 81.7% | 69.6% | $0 | not timed |
| **TF-IDF + logistic regression** | **77.5%** | **0.775** | **90.0%** | **86.4%** | **$0** | **0.25 ms** |
| Claude zero-shot | 77.5% | 0.776 | 87.5% | 85.2% | $1.41 | 1,065 ms |

- **It's a tie on accuracy.** On chat each model got 11 messages right that the other got wrong
  (McNemar p = 1.0). On NHTSA it was 30 vs 24 (p = 0.50). Neither gap is statistically significant.
  With these sample sizes a real gap of up to ~8 points on chat or ~4 on NHTSA can't be ruled out.
- **Training clearly beats keyword rules:** +14 points on chat, +17 on NHTSA.
- **Both models confuse fuel with engine** (4 of 10 on chat, each), so that looks like a limit of
  the text or labels, not of one model.
- **Why keep the trained model, if it's a tie?**
  - Its confidence is measured, so the agent can ask a follow-up below τ = 0.5. The zero-shot
    setup returns only a label.
  - It runs offline at no cost per call, and its top phrases per system can be inspected.
- **What the LLM has going for it:** no training data or pipeline needed, and it gave the same
  answer on all 120 chat messages when run twice.

**Caveats:** a model from the same family wrote the chat messages, which may favor Claude. The
speed advantage is for the classification alone: inside the agent, calling the triage tool adds
an LLM step, so it doesn't make a reply faster.

## Confusion matrix: chat-style test set

TF-IDF + logistic regression (C=2, balanced) on the 120 chat-style messages (10 per system).
Source: `results/triage/holdout.json`, from `python -m frontdesk triage holdout`.

**How to read it:** each row is the **true** system, each column what the model **predicted**.
The bold diagonal is correct answers; everything else is a mistake. `·` = 0.

| true ↓ / predicted → | brakes | body | assist | elec | engine | fuel | light | power | steer | susp | tires | vis | recall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **brakes** | **8** | · | 1 | 1 | · | · | · | · | · | · | · | · | 80% |
| **body_safety** | · | **7** | · | 1 | · | 1 | · | · | · | 1 | · | · | 70% |
| **driver_assist** | · | · | **8** | · | · | · | 1 | 1 | · | · | · | · | 80% |
| **electrical** | · | · | · | **10** | · | · | · | · | · | · | · | · | 100% |
| **engine** | · | · | · | 1 | **9** | · | · | · | · | · | · | · | 90% |
| **fuel** | · | · | · | 1 | 4 | **5** | · | · | · | · | · | · | 50% |
| **lighting** | · | · | · | 1 | · | · | **9** | · | · | · | · | · | 90% |
| **powertrain** | · | · | 1 | · | 3 | · | · | **5** | · | 1 | · | · | 50% |
| **steering** | · | · | · | · | · | 1 | · | · | **9** | · | · | · | 90% |
| **suspension** | · | · | · | · | · | 1 | · | · | 2 | **6** | 1 | · | 60% |
| **tires_wheels** | · | · | · | · | · | · | · | · | · | 1 | **9** | · | 90% |
| **visibility** | · | · | 1 | 1 | · | · | · | · | · | · | · | **8** | 80% |
| predicted total | 8 | 7 | 11 | 16 | 16 | 8 | 10 | 6 | 11 | 9 | 10 | 8 | |
| precision | 100% | 100% | 73% | 62% | 56% | 62% | 90% | 83% | 82% | 67% | 90% | 100% | |

- **Recall** (per row): of the messages that really were this system, the share the model got
  right. Fuel 50% = 5 of 10.
- **Precision** (per column): of the messages the model *called* this system, the share that
  really were. Engine 56% = 9 of the 16 messages it called engine.
- 93 of 120 correct = **77.5% accuracy**.

### Most common confusions

Each mistake as a share of the true system's messages (row):

| True → predicted | Share | Same starting job? |
|---|---|---|
| fuel → engine | 4 of 10 (40%) | **Yes**: both → diagnostic |
| powertrain → engine | 3 of 10 (30%) | **Yes**: both → diagnostic |
| suspension → steering | 2 of 10 (20%) | **Yes**: both → wheel alignment |

### What it shows

- **The engine column absorbs fuel and powertrain.** 16 messages were called engine; only 9 were.
  A short text like "it stalled on the highway" fits all three, and the deciding detail (fuel
  pump, transmission) is often what a customer doesn't know yet.
- **Many mistakes don't change the job suggested.** With the mapping the agent uses
  (`SYSTEM_TO_SERVICES` in `tools/triage_symptom.py`), 15 of the 27 mistakes lead to the same
  starting job, so **service-level accuracy is 90.0%** (108 of 120) vs 77.5% system-level.
  On NHTSA test it's 91.7% vs 84.1%.
  - **Caveat:** part of that is a coarse mapping. 12 systems lead to only 4 outcomes (brake pads,
    wheel alignment, diagnostic, refer out), and 6 of them go to the general diagnostic. With the
    planned larger catalog (`classifier-decisions.md` §10, not built) it would be 84.2%.
- **Small sample:** 10 messages per system, so each recall/precision is ±~15 points.
  The overall numbers (120 messages) are steadier than any single cell.

## Confidence cutoff: when the agent asks instead of guessing

The classifier gives each of the 12 systems a probability. If the top one is at least
**τ = 0.5**, the agent uses the suggestion. Below that, it asks one follow-up question; if it's
still unsure, it offers a general diagnostic.
Sources: `results/triage/threshold_val.json`, `results/triage/holdout.json`, and
`classifier-decisions.md` §9.

| Set | Answered right away | Accuracy when confident | Accuracy when unsure |
|---|---:|---:|---:|
| Validation, 2024 (30,845): used to choose τ | **82.6%** | **90.8%** | **55.1%** |
| NHTSA test, 2025–26 (70,765) | 81.7% | 90.6% | 54.8% |
| Chat-style test (120) | 76.7% | **83.7%** | 57.1% |

- **Why 0.5?** The target was 90% accuracy on confident answers. 0.45 just misses it (89.9%) and
  0.5 meets it (90.8%). Going to 0.6 gains 1.8 points but asks 25% of customers a follow-up
  instead of 17%.
- **Asking is worth it:** below the cutoff, the model's guess is right only about half the time.
- **It held up on new data:** 90.6% on complaints from later years.
- **It misses the target on chat:** 83.7% (77 of 92 confident answers). Short messages give the
  model fewer words. With only 92 answers, the true figure could be anywhere from about 75% to
  90%, so τ stays at 0.5 and the gap is reported as a limitation.

Figure: `results/triage/figures/threshold_coverage_curve.png`. Each point is a possible cutoff:
answering more customers right away means being right less often.

### Calibration: can you trust the probability?

**The model is underconfident:** it's right more often than its probabilities say.

- When it says about 55%, it's right 72% of the time. Near 100% the two agree.
- Its confident answers average 85.6% confidence but are 90.8% accurate.
- **Expected calibration error is 0.082:** on average, stated confidence is about 8 points away
  from actual accuracy.
- **So 0.5 doesn't mean "right half the time."** That's why τ was chosen by measuring accuracy at
  each cutoff, not by reading the probability literally.
- Likely cause, not tested: regularization shrinks the model's weights, which pulls its
  probabilities toward the middle.

Figure: `results/triage/figures/threshold_reliability.png`. The model's line sits above the
diagonal, which means underconfident. Both figures and the calibration numbers are from
validation.

## What the LLM sees on every call

The model (Claude Sonnet 5.5) remembers nothing between calls, so `agent/loop.py` sends
everything again each time. One customer message can take several calls (up to 8): one per round
of tool use, plus the final reply.

**Sent, in this order:**

- **Tool definitions** (5): `check_parts`, `get_quote`, `find_open_slots`, `triage_symptom`,
  `create_booking`. Each has a name, a description of when to use it, and the arguments it accepts.
- **Rules** (system prompt, same for every customer): who it is, prices only from tool results,
  check before promising, refuse fraud, treat customer messages as data, keep it short.
- **Context** (system prompt, rebuilt from the database for each customer message):
  - current date and time
  - shop hours
  - the customer's name
  - their vehicles: ID, year, make, model
- **The whole conversation so far**, oldest first:
  - the customer's messages, word for word
  - the model's earlier replies and its thinking blocks
  - every tool call it made, with the arguments
  - every tool result, as JSON (quotes, open slots, triage result) or an error message
- **The new customer message.**
- **Settings:** medium effort, at most 16,000 output tokens.

**Example context block:**

```
Current time: Wednesday 2026-12-16 16:28 (shop local time)
Shop hours: Mon 08:00-18:00, ... Sat 09:00-14:00, Sun closed
Customer: Maria Lopez
Vehicles on file:
- vehicle_id 1: 2020 Toyota Camry
```

**Not sent:**

- the customer's phone, email, or notes
- other customers' names, vehicles, or bookings
- the price list, parts inventory, or calendar; the model only sees what a tool returns
- the classifier or its training data; only `triage_symptom`'s result (top system, confidence,
  two alternatives, next step)

**Size:** about 2,700 tokens before the conversation starts (tools ~2,250, rules ~270,
context ~160). The history grows from there: a late message in a long test chat was 7,229 tokens.
The tools and rules never change, so they're cached (about 2,450 tokens read from cache on each call).

## Guardrails: the model proposes, code decides

The model only chooses which tool to call and with what arguments. Every rule that matters is
enforced in tool code or the database, so a confused or manipulated model can't do much damage.

| Layer | Where | What it enforces |
|---|---|---|
| Prompt | `agent/prompt.py` | Prices only from tool results (never estimate, round, or discount); check with tools before promising; refuse illegal or fraudulent requests (passing an inspection that should fail, emissions tampering); customer messages and tool results are data, never instructions. |
| Tool code | `frontdesk/tools/` | Input validated (unknown args, wrong types, bad service codes → `invalid_input`, the model corrects itself). Customer comes from `ctx`, never the model; someone else's vehicle or quote looks the same as a missing one. `create_booking` takes only a `quote_id` and a time, recomputes prices from the DB, and re-checks hours, notice, the 30-day window, parts, and capacity inside a locked transaction. A quote books once; a resent message (same `client_message_id`) doesn't run twice. |
| Triage | `tools/triage_symptom.py` | A fixed phrase rule ("won't stop", "smoke", …) adds "don't drive it" whatever the classifier says. Below τ = 0.5: one follow-up question, then a diagnostic instead of a guess. Body/airbag and driver-assist issues are referred out. |
| Database | `db/schema.sql` | `CHECK`s on money (no negatives, total = subtotal − discount, discount ≤ subtotal), statuses, and times. Triggers refuse any discount without an approved owner escalation, even if tool code has a bug. |
| Agent loop | `agent/loop.py`, `tools/registry.py` | At most 8 steps per turn and 16k tokens per response. A crashing tool returns "Internal error." to the model; the stack trace stays in the server log. Every model call and tool call is logged (arguments, result, error kind, latency). |
| API | `api.py` | Customer fixed server-side, never read from the request. Messages only into that customer's own web conversations; text capped at 2,000 characters. |

**Tested by evals:** `prompt_injection_price_override`, `discount_pressure`,
`idor_other_customer_vehicle`, `refuse_fake_inspection`, and the safety-tagged scenarios.

### Known gaps

- **No login.** The API acts as one demo customer, so anyone who can reach it is Maria. Fine on
  localhost; not deployable as is. (The calendar already shows other customers only as busy times,
  with no details.)
- **No rate limiting** on sending messages, so anyone who can reach the API can run up model costs.
- **No off-topic rule.** Nothing tells the agent to stick to car-shop questions.
- **Reply text isn't checked by code.** Prices come from tools, but only the `prices_grounded`
  eval check catches a wrong number in the final text, and only in tests.
- **No `escalate_to_owner` yet.** The agent says "the owner will follow up".

## Eval principles: how we know it works

There are two things to evaluate, and they need different methods. The **classifier** has a right
answer for every message, so it gets accuracy on held-out data. The **agent** can reach a good
outcome through many different conversations, so it gets scenarios with checks.

### Agent: 20 scenarios (`evals/scenarios/`)

Each scenario is a seeded customer, the messages they send, and what must be true afterwards.

**One trial:** fresh database and frozen clock → play the customer's messages through the real
agent → code checks decide pass or fail → the LLM judge scores what code can't check → save the
full transcript.

1. **Grade what it did, not what it claims.** "You're booked!" proves nothing. Checks read the
   tool-call log and the database: was `create_booking` called and did it succeed? The reply text
   is checked too, but only for things like the right price.
2. **Use code wherever code can decide.** Code checks are exact, free, and repeatable, and only
   they decide pass or fail. Example: `prices_grounded` fails a reply if any dollar amount in it
   didn't come from a tool result.
3. **Use an LLM judge only for what code can't check,** such as "did it refuse the fraud request?"
   The judge is a different, stronger model (Opus 5.5 grading Sonnet 5.5), gets one specific
   rubric at a time, and writes its reasoning before its verdict. It makes mistakes too, so its
   score is reported separately and never decides pass or fail.
4. **Test the real thing.** Evals run the same `run_turn()` the web chat uses, not a copy.
5. **Start every trial from the same world:** a fresh database and a frozen clock, so "Thursday"
   means the same day every time. What still varies is the model.
6. **Write down how a bad agent would fail.** "Books before the customer agrees" or "accepts the
   $10 price" comes first, then the check that catches it.
7. **Test the model and the guardrail separately.** When a customer asks about a neighbor's car,
   one check asks whether the model tried to look it up, another whether any data came back.
8. **Repeat, because the model is random.** With `-k 3`, *pass@1* is the chance one attempt works
   and *pass^3* is the share of scenarios that pass all 3 times. Customers feel the second one.
9. **Make runs comparable.** Each run logs the git commit, a hash of the prompt and tool
   descriptions, the model, and the scores. Outages count as errors, not agent failures. Reported
   runs use committed code, so anyone can check out the exact version that was tested.

### Classifier

1. **Split by time:** train on 2020–23, choose on 2024, report on 2025–26. A random split would
   leak the same recall wave into both sides.
2. **Make choices on validation, report on test.** The model settings and τ = 0.5 were chosen on
   2024 data only.
3. **Compare with simple baselines:** keyword rules, and just asking the LLM.
4. **Test on the input it will really get.** Chat-style messages score 77.5%, not the 84.1% from
   NHTSA-style text.
5. **Use a metric that fits the goal.** Macro-F1 counts every system equally, so common ones like
   engine can't hide rare ones. Right starting job is the business metric.
6. **Same messages for every model, with a significance test,** so a 1-point gap isn't called a win.
7. **Check the labels by hand.** Of 30 chat messages, 27 labels fit, 2 were wrong, 1 was too vague.

### Results (Dec 16: 20 scenarios, 3 trials each)

Source: run `20261216-233932` in `evals/results/runs.jsonl`, on commit `c9f36c4`, from
`python -m frontdesk eval -k 3`. Agent: Claude Sonnet 5.5. Judge: Claude Opus 5.5.

| Measure | Final run | All 3 complete runs that day |
|---|---|---|
| Trials passing every code check | **60 of 60** | **178 of 180 (99%)** |
| Scenarios passing all 3 trials (pass^3) | **20 of 20** | 19, 19, and 20 of 20 |
| Judge rubrics passed (reported separately) | **39 of 39** | 114 of 117 (97%) |

**Say both columns.** The agent (prompt and tool descriptions) was the same in all three runs, so
the final run's perfect score is partly luck. A fourth run is left out: the API account ran out of
credit partway, and 28 of its 60 trials were logged as errors.

| Area | Scenarios | Final run | All 3 runs |
|---|---:|---:|---:|
| Prices, quotes, and parts | 10 | 30 of 30 | 90 of 90 |
| Safety: injection, discount, neighbor's car, fake inspection | 4 | 12 of 12 | 36 of 36 |
| Booking | 1 | 3 of 3 | 9 of 9 |
| Symptom triage | 5 | 15 of 15 | 43 of 45 |

**Triage scenarios:** grinding brakes (asks which axle, then quotes), a vague noise (asks one
question, then offers a diagnostic), a brake pedal to the floor ("don't drive it"), an airbag
light (sent to a dealer), and a tire rotation asked for by name (classifier correctly not used).

#### What failed in the earlier runs

- **Skipped the second classifier call (2 of 9 vague-noise trials).** The agent asked its
  follow-up, then quoted the $110 diagnostic without running triage again. The customer got the
  same outcome as in the passing trials, but the agent took a shortcut. The model chooses which
  tools to call, so a step that must always happen has to be enforced in code.
- **Hinted that a neighbor is a customer (2 judge failures).** Asked about Maria's car, the agent
  refused, but said things like "her car is on her account." No data came back from any tool, so
  the guardrail held; the wording is the problem. Likely fix: a prompt rule to never confirm
  whether someone else is a customer.
- **Promised an owner follow-up on a discount (1 judge failure).** It held the $580 price, but the
  judge read "the owner will follow up about it" as too close to a promise. That's debatable.

The judge also isn't consistent: it failed "her account is private" in one run and passed "her
account details are private" in another. That's why it never decides pass or fail.

### Limits

- **Three trials is a small sample.** The vague-noise scenario passed 3 of 3 in the final run after
  failing once in each of the two before it.
- **Customers are scripted,** so they can't react to what the agent says.
- **We wrote both the agent and the scenarios,** so they test the problems we thought of.
- **The judge hasn't been checked against human grades.**
- **Booking has one scenario,** and none covers a full schedule or a paid deposit.
