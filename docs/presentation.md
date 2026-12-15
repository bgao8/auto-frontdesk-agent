# Presentation notes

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
| fuel → engine | 4 of 10 (40%) | **Yes**: both → engine diagnostic |
| powertrain → engine | 3 of 10 (30%) | No: transmission vs engine diagnostic |
| suspension → steering | 2 of 10 (20%) | **Yes**: both → alignment & suspension check |

### What it shows

- **The engine column absorbs fuel and powertrain.** 16 messages were called engine; only 9 were.
  A short text like "it stalled on the highway" fits all three, and the deciding detail (fuel
  pump, transmission) is often what a customer doesn't know yet.
- **Many mistakes don't change the job booked.** Using the system → service table
  (`classifier-decisions.md` §3), 8 of the 27 mistakes lead to the same starting service, so
  **service-level accuracy is 84.2%** (101 of 120) vs 77.5% system-level.
- **Small sample:** 10 messages per system, so each recall/precision is ±~15 points.
  The overall numbers (120 messages) are steadier than any single cell.
