# Symptom classifier: decisions

The ML component added for the course project (MG-UY 2804, final exam presentation
**Thursday 2026-12-17**). Every decision made so far, with **what** was decided and **why**,
organized around the three perspectives the course grades: business, engineering/evaluation,
and responsible AI. Decisions were made 2026-12-06. Open questions are at the end.

Theme, carried over from the agent design:

> **The model handles language. Code handles decisions.**
> The classifier suggests a likely vehicle system; deterministic code turns that into a service,
> a price, a time slot, and any safety warning.

---

## 1. The problem (business)

- **Who:** customers of a small auto repair shop, texting the front-desk agent.
- **Problem:** customers describe *symptoms* ("it grinds when I brake"), not *services*. The shop
  needs to know which job to book, because jobs differ in **length, equipment, and parts**.
  Booking the wrong job wastes a slot, ties up the wrong equipment, or means an extra visit.
- **What the classifier does:** maps the customer's description to the most likely vehicle
  system, which code maps to the right starting service. It decides slot length, which
  equipment is reserved, and whether parts are checked.
- **Value to measure:** service-level accuracy (did we suggest the right starting job?),
  fewer mis-sized bookings, front-desk time saved.

### Alternatives (for "why AI?")

| Approach | Handles messy conversation | Predictable | Cost |
|---|---|---|---|
| Web form with dropdowns | No; the customer must already know the category | Fully | ~Free |
| Keyword rules ("brake" → brakes) | Partly; misses synonyms, negation, mixed symptoms | Fully | Free |
| Fixed pipeline (always triage → quote → book) | Poorly; breaks on two requests, a vehicle change, small talk | Fully | Cheap |
| LLM alone, no classifier or guardrails | Yes | No | LLM cost + risk |
| **LLM agent + trained classifier + code guardrails (ours)** | Yes | Outcomes yes, steps no | LLM cost per message |

The keyword rule and the LLM alone are also **baselines in the evaluation** (§7), so "why AI"
gets a measured answer, not just an argued one.

---

## 2. Dataset

**Source:** NHTSA (US National Highway Traffic Safety Administration), Office of Defects
Investigation, public **vehicle safety complaints** database.

| File | URL |
|---|---|
| 2020–2024 complaints (76 MB zip) | `https://static.nhtsa.gov/odi/ffdd/cmpl/COMPLAINTS_RECEIVED_2020-2024.zip` |
| 2025–2026 complaints (46 MB zip) | `https://static.nhtsa.gov/odi/ffdd/cmpl/COMPLAINTS_RECEIVED_2025-2026.zip` |
| Field definitions (51 tab-separated columns) | `https://static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt` |

- **Snapshot:** downloaded 2026-12-06. NHTSA updates the 2025–26 file daily; the zips in
  `data/nhtsa/raw/` are frozen so the test set doesn't change before the exam.
- **Reproduce:** `python -m frontdesk triage data` (downloads if missing, ~20 s to build).
- **Who writes it:** vehicle owners reporting safety problems, mostly via the NHTSA website
  (~77%) and the phone hotline (~22%; typed by NHTSA staff, often ALL CAPS: "THE CONTACT OWNS A…").
- **Labels:** each complaint is tagged with one or more components (ENGINE, SERVICE BRAKES, …).
  Likely chosen by the filer from a list (**not yet confirmed**), so labels are probably
  self-reported and noisy, not verified by a mechanic.
- **Use rights:** published US government data, free to use. Cite NHTSA on the dataset slide.

### What profiling showed (2020–2024)

| Finding | Consequence |
|---|---|
| 292k complaints, 419k rows (one row per complaint × component) | Plenty of data; must group rows by complaint ID (`ODINO`) |
| 30% of complaints have 2–3 components | Single-label needs a rule for them (§4) |
| 51 top-level categories, with duplicates ("SERVICE BRAKES" vs "SERVICE BRAKES, HYDRAULIC") | Merge into 12 systems (§3) |
| Fine sub-components mostly missing in recent years (can't tell pads from ABS; a battery component appears only 375× in 2020–24) | Predict systems, not parts or services |
| No routine maintenance (oil change, rotation, inspection): it's a *safety* database | Classifier only handles "something's wrong"; maintenance requests are asked for by name |
| "UNKNOWN OR OTHER" is the 3rd-largest category (41k rows) | Not a real class; ignored |
| Median 83 words, 28% ALL CAPS, 25% mention recalls; chat messages are 10–20 words | Domain shift → chat-style test set (§8) |
| Junk text ("See attached document for complaint") | Filtered |
| Class mix drifts: driver_assist 6% → 8%, body_safety 16% → 13% from 2020–24 to 2025–26 | Justifies the time-based split (§5) |

### Limitations (slide material)
1. US only, and only owners who chose to file a federal complaint, not typical shop customers.
2. Safety defects, not wear and tear (worn pads, dead batteries are under-represented).
3. Labels likely self-reported and unverified.
4. Long, formal text vs short chat messages.

---

## 3. Labels: 12 vehicle systems

| System | NHTSA categories merged | Train (2020–23) | Val (2024) | Test (2025–26) | Shop response |
|---|---|---|---|---|---|
| engine | Engine; Engine and Engine Cooling | 27,657 | 10,285 | 22,293 | Engine diagnostic |
| body_safety | Air bags, seat belts, seats, structure, latches/locks | 25,401 | 6,571 | 12,540 | Refer out (dealer / recall) |
| powertrain | Power train | 17,391 | 5,319 | 14,212 | Transmission diagnostic |
| electrical | Electrical system | 16,441 | 4,413 | 11,757 | Electrical & battery test |
| steering | Steering | 13,958 | 3,903 | 6,110 | Alignment & suspension check |
| brakes | Service brakes (all variants), parking brake | 12,274 | 3,776 | 6,108 | Brake inspection |
| driver_assist | Forward collision avoidance, lane departure, back-over prevention, ESC, traction control, vehicle speed control | 9,333 | 2,898 | 8,119 | Refer out (dealer / recall) |
| fuel | Fuel/propulsion; fuel system gasoline/diesel/other; hybrid propulsion | 8,873 | 3,113 | 5,336 | Engine diagnostic |
| visibility | Visibility; visibility/wiper | 8,261 | 1,556 | 3,135 | Wiper replacement |
| lighting | Exterior lighting | 4,888 | 1,207 | 1,991 | Bulb replacement |
| suspension | Suspension | 4,533 | 893 | 1,909 | Alignment & suspension check |
| tires_wheels | Tires; wheels | 3,492 | 809 | 1,530 | Alignment & suspension check |
| **Total** | | **152,502** | **44,743** | **95,040** | |

Code: `frontdesk/triage/labels.py`. Only the top-level category (before the first `:`) is used.

| Decision | Why |
|---|---|
| Predict **vehicle systems**, map to services in code | No service labels exist in the data, and hand-labeling isn't feasible in 10 days. The mapping also guarantees the model can never suggest a service the shop doesn't offer. |
| Keep all **12** systems (not merge down to ~7) | The service catalog is being expanded so most systems lead to a *different* job (§10). Finer labels also give the mechanic more information, and engine/powertrain/fuel confusions become an analysis point. Add a **service-level metric** so harmless confusions (engine vs fuel → same job) aren't penalized. |
| Keep **body_safety** and **driver_assist** as classes | Recognizing "this is an airbag/recall issue, go to a dealer" is useful and responsible. Dropping them would force those complaints into engine or electrical. |
| **Ignore** categories with no system (UNKNOWN OR OTHER, EQUIPMENT, trailer hitches, fire-related, …) | They carry no information about which system failed. A complaint tagged "brakes + unknown" counts as brakes; one tagged only "unknown" is dropped. |
| Label space is separate from the service catalog | Adding or merging labels means editing the mapping table and retraining; tool schemas don't change. |

---

## 4. Task framing: single-label

| Decision | Why |
|---|---|
| **Single-label:** softmax over 12 systems; predict the most likely one | Simpler to build, train, and explain (one answer, accuracy, one confusion matrix). Chosen over multi-label for simplicity. |
| Multi-system complaints from **train/val years are dropped** (66k) | Keeping them with one randomly chosen label would teach the model contradictions. |
| Multi-system complaints from **test years** go to a separate `test_multi` set (37.6k) | A prediction counts as correct if it matches **any** of the true systems. Gives an honest answer to "what about ambiguous complaints?" at no cost. |
| **Known limitation** | We don't train on the ambiguous, multi-system cases, which are some of the hardest real ones. |

Consequences of single-label:
- **"Unsure" rule:** if the top probability is below a cutoff **τ = 0.5** (chosen on the
  validation set, §9), the agent asks one follow-up question instead of trusting the guess; still
  unsure → a general diagnostic.
- **Safety moves out of the model:** handled by a deterministic phrase rule (§9), not per-class
  thresholds.

---

## 5. Splits

| Decision | Why |
|---|---|
| **By date received:** train 2020–2023, val 2024, test 2025–2026 | Mirrors deployment: learn from the past, predict the future. Catches drift (new car features → new complaint types). A random split would be optimistic: test complaints from the same months and the same recall waves as training. |
| **By complaint ID**, never by row | Rows repeat once per component; a row-level split leaks the same complaint into train and test. |
| **Dedupe within each split:** identical text, same label → keep one; identical text, different labels → drop all copies | Exact copies inflate counts; contradictory copies are pure label noise. |
| **Dedupe across splits:** text already in an earlier split is removed from later ones | The model is never tested on a complaint it trained on (~350 removed). |

Final sizes: **train 152,502 · val 44,743 · test 95,040 · test_multi 37,595.**

---

## 6. Cleaning

Code: `frontdesk/triage/data.py`.

| Step | Dropped | Why |
|---|---|---|
| Keep product types **V (vehicle)** and **T (tires)** only | 2,181 | Equipment and child-seat complaints aren't shop work. Tire complaints kept because tires_wheels is the smallest class and these are the "my tire blew out" messages it needs. |
| Drop complaints with no usable system | 34,323 | §3 |
| Drop text under 5 words or that is only "see attached …" | 4,676 | No signal. The rule only matches text that is *entirely* "see attached …"; a real complaint starting "See attached photos. The brakes failed…" is kept. |
| Dedupe (§5) | ~2,900 | |

| Decision | Why |
|---|---|
| Text is stored **as written** (whitespace normalized); each model lowercases itself | The LLM baseline and the chat-style rewrite get readable text, not ALL CAPS lowercased. |
| Only needed columns are kept: complaint ID, date received, make, model, year, source (owner/staff), label, text | **Privacy:** names, cities, VINs, and dealer details from the raw file never reach the processed data. Complaint text itself may still contain personal details; noted as a limitation. |

### Owner-written vs staff-written complaints (decided: train on owner-written only)

NHTSA's complaint-type field (`CMPL_TYPE`) says who wrote the text: **IVOQ** = the owner, online;
everything else (mostly **EVOQ**, the hotline) = NHTSA staff writing up the call in a template:
"The contact owns a 2015 Kia Rio. The contact received notification of NHTSA Campaign Number:
23V652000 **(Service Brakes, Hydraulic)**…". Every processed row is tagged `source = owner | staff`.

| Finding | Number |
|---|---|
| Staff-written share | 26% of train, 31% of val, 26% of test |
| NHTSA category names appear almost only in staff text | In train: "service brakes" 4.6% of staff texts vs 0.1% of owner; "fuel system" 4.1% vs 0.3%; "power train" 4.4% vs 0.3% |
| Staff text often includes the dealer's diagnosis | e.g. "the cam phasers were fractured"; a customer wouldn't know this yet |
| Model trained on everything scores much higher on staff text | val accuracy 0.931 staff vs 0.846 owner: the overall number was inflated |

| Decision | Why |
|---|---|
| **Train on owner-written complaints only** (113,538 of 152,502) | Chat customers write like owners, not like NHTSA staff. The model should learn customer language, not read the label off the text. |
| Keep staff-written complaints in **val/test**, report them **separately** | The headline number is **owner-written** (the closest proxy for chat); models are chosen on owner-written val macro-F1. |
| Detect by the `CMPL_TYPE` field, not by matching "The contact owns" | The field is NHTSA's own record and also catches variants the text pattern misses ("TL* The contact…", "The contact's wife…"): in train, 13.5k of 39k staff texts don't start with "The contact owns". |

**Result (val 2024, TF-IDF + LR, C=2, balanced):**

| Trained on | Owner-written val (acc / macro-F1) | Staff-written val |
|---|---|---|
| All complaints (152k) | 0.846 / 0.842 | 0.931 / 0.899 |
| **Owner-written only (114k)** | **0.846 / 0.842** | 0.882 / 0.829 |

Dropping a quarter of the training data cost **nothing** on owner-written text. The staff-written
complaints only helped the model score staff-written complaints: they taught it NHTSA's phrasing,
which customers don't use.

---

## 7. Models (the comparison ladder)

The course covered linear/logistic regression, k-means, CNNs, RNNs, and high-level transformers
and agents. Model choices map to those.

| # | Model | Role | Course concept |
|---|---|---|---|
| 1 | **Keyword rule** ("brake" → brakes, …) | Non-AI baseline. If the trained models barely beat it, that's a finding. | — |
| 2 | **TF-IDF + logistic regression** | **Main model.** Counts words and two-word phrases, weighted by rarity; keeps word order only within adjacent pairs. Fully explainable: top words per class. | Logistic regression |
| 3 | ~~**1D CNN**~~ **Skipped (time)** | Would test whether word order beyond adjacent pairs helps. Cut to make room for the chat-style test set and the LLM comparison; listed as future work. | CNNs |
| 4 | **Claude zero-shot** | The "why not just use an LLM?" comparison: accuracy, cost per call, latency, consistency. | Transformers / LLMs |
| — | ~~**k-means**~~ **Skipped (time)** | Would check whether merged categories hold together and what's inside "UNKNOWN OR OTHER". Future work. | k-means |

**Zero-shot result (#31):** a tie. Chat: 77.5% each. A random 500 from NHTSA test: 86.4% trained vs
85.2% Claude (McNemar p = 0.50). Claude costs $1.41 per 1,000 chat messages and takes ~1 s; the
trained model is free and takes 0.25 ms. **Decision: keep the trained model**, because its
measured confidence drives the follow-up question (§9) and it runs offline. Full table:
`presentation.md`.

| Choice | Why |
|---|---|
| Claude Sonnet 5.5 at low effort | It's the model the agent already runs on, so it's the real alternative to having a classifier. |
| One prompt, written once and not tuned | Tuning it on the test messages would inflate its score. A better prompt might do better. |
| Same messages for every model, with a paired test | Differences come from the models, not from which messages each one got. |

**Why the CNN and k-means were cut (decided 12-08):** one week to the exam. The open question
with the most impact on the agent is the gap between long NHTSA text and short chat messages, not
word order, so time went to the chat-style test set (§8), the Claude comparison, and the
confidence cutoff (§9). Keep both as future work unless the course rubric requires them.

Considered and rejected:

| Option | Why not |
|---|---|
| GRU / RNN | CNN is simpler and faster to train (minutes, not tens of minutes), has fewer moving parts, and CNNs are likely more familiar from class. Expected results are similar. |
| DistilBERT fine-tuning | Biggest time risk, and the hardest to explain end to end; transformers were only covered at a high level. |
| Sentence embeddings + logistic regression | Same reason: relies on transformer internals the course didn't cover in depth. |

**Expectation to set honestly:** on this kind of text, TF-IDF + logistic regression is a strong
baseline and may win or tie. A neural model probably adds a few points at most. Either result is
a valid finding; keeping the simpler model when it's as good is engineering judgment.

---

## 8. Test sets

| Test set | Size | Measures |
|---|---|---|
| NHTSA `test` (2025–26, single-system) | 95,040 | Accuracy on future complaints, same style as training |
| NHTSA `test_multi` (2025–26, multi-system) | 37,595 | Prediction matches *any* true system |
| **Chat-style test set** | 120 (10 per system) | Accuracy on the kind of input the agent actually gets |

| Decision | Why |
|---|---|
| Build a chat-style test set because training text is long and formal, chat is short | Without it, the demo runs on input that was never measured. The gap between NHTSA-test and chat-test accuracy is a headline result. |
| **The LLM writes it:** Claude rewrites held-out complaints as short customer messages; labels carry over | Fast, and the source complaint provides a real label. |
| **Known bias:** Claude writes the test *and* is one of the compared models, so the test may favor Claude | Mitigation: Brandon spot-checked 30 messages: 27 labels fit, 2 were wrong, 1 was too vague. The limitation is stated on the slide. |

---

## 9. Agent integration

### Who decides what

| Who | Decides | Based on |
|---|---|---|
| **Classifier** | Which system is most likely (brakes 0.91, …) | Patterns learned from NHTSA; sees only the text it's given |
| **Code** (`triage_symptom`) | Suggested service, "unsure", safety warning, refer-out | Rules: system → service table, cutoff τ, danger phrases |
| **Code** (`get_quote`) | Price, duration, parts, stock, deposit | The shop's database |
| **LLM agent** | Which tools to call, in what order, with what input; when to ask a follow-up; wording | Conversation, tool descriptions, system prompt, `next_step` |

The agent judges **control flow** (whether, when, and in what order to call tools). Code judges
**outcomes** (service, price, safety, scheduling).

| Decision | Why |
|---|---|
| Triage is a **tool** (`triage_symptom(description)`), not an automatic step on every message | The agent calls it only for symptoms. "I need an oil change" or "what are your hours?" skip it. Running it on everything would make this part a fixed pipeline, and the safety rule could misfire ("I want to stop by Thursday"). Risk: the agent skips triage and guesses. Mitigation: prompt instruction + eval scenarios that assert triage was called (and *not* called for direct requests). |
| The classifier receives the **customer's own words**, verbatim | If the LLM paraphrased ("customer reports brake issue"), the classifier would just read the LLM's own diagnosis and add nothing. A symptom spread over several messages is joined. Checkable in evals: triage input vs transcript. |
| When unsure (top probability < τ): **one follow-up question**, then re-run triage on the combined text; still unsure → general diagnostic | A real agent behavior that feeds back into the model. Capped at one question so the customer isn't interrogated. |
| **Customer override:** an explicit request ("it's my brakes") wins over the classifier | The mechanic diagnoses anyway; the model's suggestion isn't a diagnosis. Human-override point for governance. |
| **Deterministic safety rule runs before the model:** phrases like "won't stop", "pedal to the floor", "smoke" → "don't drive it, we'll arrange a tow" | Safety must not depend on a model's probability. |
| The classifier's output is a **suggested starting job, not a diagnosis** | A mechanic diagnoses. Human oversight. |

### Confidence cutoff τ (decided: 0.5)

The triage tool trusts the classifier only when its top probability is at least τ. Measured on
owner-written val (30,845 complaints; overall accuracy 84.6%) by `python -m frontdesk triage
threshold` (`frontdesk/triage/threshold.py`):

| τ | Coverage (suggestion right away) | Accuracy when confident | Accuracy when unsure |
|---|---|---|---|
| 0.40 | 89.2% | 88.9% | 48.8% |
| 0.45 | 86.0% | 89.9% | 52.2% |
| **0.50** | **82.6%** | **90.8%** | **55.1%** |
| 0.60 | 75.4% | 92.6% | 60.1% |
| 0.80 | 57.9% | 95.4% | 69.8% |

| Decision | Why |
|---|---|
| **Target: suggestions right at least 90% of the time** | A wrong suggestion costs a mis-sized booking (a mechanic still catches it at the shop); a follow-up question costs a little friction, and there's only one. 9 in 10 balances the two. |
| **τ = 0.5**: the lowest round cutoff that meets the target | acc(τ) = P(correct \| top probability ≥ τ), measured by counting. 0.45 gives 89.9% (misses), 0.5 gives 90.8%. A higher τ only sends more customers to a follow-up: 0.6 would ask 25% instead of 17%. A round number on a 0.05 grid; the exact crossover (~0.46) would claim precision the data doesn't have. |
| **Hard-coded**, not recomputed at runtime | Changing it should be a deliberate, reviewed decision. The script reports whether τ still meets the target after a retrain. |
| Below τ, the model's guess is right only 55% of the time | About a coin flip, so asking is clearly better than guessing for that 17%. |

**Calibration:** the model is **underconfident** (expected calibration error 0.082). Complaints
it scores around 0.55 are right 72% of the time; on the confident group it averages 85.6%
confidence but is right 90.8%. So τ = 0.5 is conservative. A likely cause: L2 regularization (C) shrinks the
weights, which pulls probabilities toward the middle.

**On the held-out sets** (`python -m frontdesk triage holdout`), at τ = 0.5:

| Set | Coverage | Accuracy when confident | Accuracy when unsure |
|---|---|---|---|
| NHTSA test (70,765 owner-written) | 81.7% | 90.6% | 54.8% |
| Chat-style (120) | 76.7% | 83.7% | 57.1% |

The target holds on future complaints but **not on chat-style messages**: short text gives the
model fewer words, so its confident answers are right less often. With only 120 messages this is
a rough estimate, so τ stays at 0.5 and the gap is reported as a limitation.

Figures: `results/triage/figures/threshold_coverage_curve.png`,
`results/triage/figures/threshold_reliability.png`. Numbers: `results/triage/threshold_val.json`.

### Existing tools don't change
- `get_quote` already finds the fitting part, prices it, and flags out-of-stock items, so the
  main flow is **triage → `get_quote` → booking**.
- `check_parts` stays for direct questions ("do you have pads for my Civic?"); it's not a
  required step after triage.
- Number of labels doesn't affect the number of tools: one new tool bridges systems → service codes.

---

## 10. Expanded service catalog (option A)

**Not built (time).** The agent maps systems onto the services the shop already had
(`SYSTEM_TO_SERVICES` in `tools/triage_symptom.py`), so the 12 systems lead to 4 outcomes: brake
pads, wheel alignment, diagnostic, or refer out. The "Shop response" column in §3 and the table
below are the plan, kept as future work.

| Decision | Why |
|---|---|
| **Expand the catalog** so most systems lead to their own starting service (rather than "everything → diagnostic") | Otherwise the classifier barely changes what the agent does: 12 labels would collapse into ~4 outcomes. With distinct services, **the prediction decides slot length, equipment, and whether parts are checked**, which is the business value. |
| Rejected: shrink labels to ~5 to match the current catalog | Honest but thin: "everything else → diagnostic" would cover half the data. |
| **No schema change** | Services are already rows with duration, labor price, optional part type, and required equipment (`service_resources`); capacity logic reads them generically. |

**Proposed new services** (durations, prices, and equipment are made-up business numbers,
**pending Brandon's approval**):

| Service | Duration | Equipment | Parts |
|---|---|---|---|
| Brake inspection | 45 min | Lift | None (pads become a separate job if needed) |
| Alignment & suspension check | ~60 min | Alignment rack | None |
| Electrical & battery test | 30 min | None (no lift) | Battery, if needed |
| Engine diagnostic | 60 min | Lift | None |
| Transmission diagnostic | 90 min | Lift | None |
| Bulb replacement | 15 min | None | Headlight bulb |
| Wiper replacement | 15 min | None | Wiper blades |

Changes needed: new rows in `seed.py` (services, equipment, descriptions, parts + fitments for the
3 seeded vehicles, some out of stock); add new codes to `SERVICE_CODES` (`get_quote.py`) and
`PART_TYPES` (`check_parts.py`); update the part-type comment in `schema.sql`.
**Limitation:** a service uses at most one part type (fine for everything above).

---

## 11. Stretch: `check_recalls`

| Decision | Why |
|---|---|
| **Stretch goal** for now | Core pipeline and baselines come first. |
| Live lookup against NHTSA's public recalls API, not a second database | `recallsByVehicle?make=&model=&modelYear=` returns open recalls on demand. Optional cache of responses so the live demo survives bad Wi-Fi. |

Why it's valuable (found by testing the API on the seeded 2020 Camry: 3 open recalls, for the
fuel pump, engine, and airbag sensor):
- **Same category names as the complaint data**, so recalls map onto the 12 systems with the same
  table. Works for *any* prediction, not just refer-outs ("this may be covered by a free recall").
- **`parkIt`** ("don't drive") and **`parkOutSide`** ("fire risk") flags plug into the
  deterministic safety rule, and they come from the manufacturer, not the model.
- **Wording caveat:** a make/model/year lookup can't confirm a specific car is affected (that needs
  the VIN). The agent must say "may be affected; check your VIN at nhtsa.gov/recalls."

---

## 12. Open decisions

1. **Primary metric:** macro-F1 (every system counts equally) is what model selection already
   uses (owner-written val, §6); accuracy is reported alongside. Report both, plus "any match" on `test_multi` and service-level accuracy.
2. ~~**Class imbalance**~~ **Decided: `class_weight="balanced"`.** At the chosen C=2 it raised
   owner-written val accuracy and macro-F1 by about 0.001 (up to 0.004 at C=0.5; staff-written
   macro-F1 by up to 0.021). The smallest system still has ~2,700 owner-written training
   examples, so it's kept as cheap insurance for the chat-style test set, where small systems may do worse.
3. ~~**Approve** the proposed service durations, prices, and equipment~~ **Moot:** catalog not built (§10).
4. ~~**Who edits** `SERVICE_CODES` / `PART_TYPES`~~ **Moot:** same reason.
5. ~~**Demo scope**~~ **Decided: ends with a real booking** (`create_booking` is built).
   `list_my_bookings` and `add_vehicle` are still in the backlog.
6. ~~**τ (the "unsure" cutoff)**~~ **Decided: τ = 0.5** (≥ 90% accuracy on confident answers,
   82.6% coverage on owner-written val; §9).

---

## 13. Plan (exam 2026-12-17)

Revised 12-14 (CNN and k-means cut, §7):

| When | Work | Status |
|---|---|---|
| 12-06 | Decisions; data pipeline | ✅ |
| 12-07 – 12-13 | Keyword + TF-IDF/logistic regression baselines; evaluation code; code walkthrough | ✅ |
| 12-14 | τ and calibration (#32) | ✅ |
| 12-14 – 12-15 | Chat-style test set (#28) | ✅ |
| 12-15 – 12-16 | `triage_symptom` tool + safety rule (#34), mapped to existing services (#33 cut, §10) | ✅ |
| 12-16 | Claude zero-shot baseline (#31) | ✅ |
| 12-16 | Triage eval scenarios (#35) | ✅ |
| 12-16 | Results table + figures (#36) | |
| 12-16 – 12-17 | Slides, demo script, teammate explainer, rehearsal (#37) | |

---

## 14. Practice questions

**Business**
1. **What problem does this solve, and for whom?** → Customers describe symptoms; the shop needs
   the right job booked (length, equipment, parts). §1.
2. **Why AI? Why not a dropdown or keyword rules?** → Alternatives table (§1); the keyword rule is
   a measured baseline (§7).
3. **How would you measure value?** → Service-level accuracy; fewer mis-sized bookings and
   blocked equipment; front-desk time.
4. **Why train a model when Claude can classify?** → Measured it: they tie on accuracy. The trained
   model gives a measured confidence (so the agent knows when to ask), runs offline, and costs
   nothing per call (§7).

**Engineering & evaluation**

5. **Where does the data come from, and what's wrong with it?** → NHTSA complaints; US-only,
   safety-biased, likely self-reported labels, long formal text (§2).
6. **Why 12 classes? Why not predict services?** → No service labels; mapping in code, so the
   catalog can grow without retraining (§3, §10).
7. **What did you do with complaints tagged with several systems?** → Dropped from training;
   separate test set scored on "any match" (§4).
8. **Why split by time instead of randomly?** → Mirrors deployment; random leaks recall waves (§5).
9. **How does TF-IDF + logistic regression work? What does it miss?** → Counts words and
   two-word phrases; misses order beyond adjacent pairs and wordings it hasn't seen (§7).
10. **Why no neural network?** → Cut for time; the bigger open question was short chat text,
    not word order, so time went to the chat-style test set and the Claude comparison. Future
    work (§7).
11. **Your training text doesn't look like chat. How do you know it works on chat?** →
    Chat-style test set and its bias caveat (§8).
12. **Why macro-F1?** → Every system counts equally; accuracy is dominated by engine (§12).
13. **How did you pick the "unsure" cutoff, and can you trust the probabilities?** → Target:
    suggestions right ≥ 90% of the time. Measured accuracy on confident answers at each cutoff on
    val: 0.45 → 89.9%, 0.5 → 90.8%, so τ = 0.5 (83% answered, 17% get one follow-up). The model
    is underconfident (ECE 0.082), so the cutoff is conservative (§9).

**Responsible AI & governance**

14. **What happens if the model is wrong about brakes?** → It only suggests a starting job; a
    mechanic diagnoses; the safety phrase rule runs before the model; below τ = 0.5 the agent
    asks a follow-up instead of guessing, then falls back to a diagnostic (§9).
15. **Can the model book a service the shop doesn't do, or set a price?** → No: mapping table in
    code; prices from the database (§9, §10).
16. **What if the customer disagrees with the model?** → The customer's explicit request wins (§9).
17. **What personal data does the system touch?** → Processed data drops names, cities, VINs,
    dealers; complaint text may still contain personal details (§6).
18. **What would you need before deploying for real?** → Evaluation on real shop messages (not
    LLM-written), monitoring of drift (class mix changes, §2), confidence-based human review,
    logging of overrides, periodic retraining.
