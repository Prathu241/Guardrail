# Reproducible test case

Run: `make benchmark` (add `make benchmark-agnes` with a key). Output: `results/benchmark.json`
(every run, seed and metric) and `results/BENCHMARK.md` (tables). Runtime ≈ 1 min on a laptop CPU
without Agnes; about 25 min with `--agnes` (154 reports × 2 models, live API).
The solver runs single-threaded so that two runs give identical numbers.

## 1. Planning: MAVRYX vs urgency-first

**User and task.** A district operations officer assigns rescue crews, medical teams, food,
water and vehicles across affected zones, and replans when roads close or new requests arrive.

**Baseline (named workflow).** *Urgency-first allocation*: serve requests one at a time by
urgency, then deadline; give each the vehicle that can arrive soonest, loaded with as much as
fits; one request per trip. It obeys the same rules (skills, stock, capacity, seats, open roads),
so the comparison is about coordination, not rule-breaking.

**Inputs.** Synthetic earthquake scenarios from `scenario.generate(family, seed)`. Families are
frozen in code: development families (`dev-standard`, `dev-tight-stock`) were used while
building; the benchmark uses only the held-out families `holdout-sparse-fleet`,
`holdout-many-zones`, `holdout-late-surge` with seeds 1000-1009 (30 scenarios). Each scenario
has 3-5 zones, 1-2 needs per zone, 2-4 rescue crews, 1-2 medical teams, 2-3 vehicles, random
small-vehicle-only roads, 1-2 road closures and 1-3 new requests at random times.

**Method.** Closed loop in the simulator for both policies with common random numbers (the same
travel-time noise per road per hour). Each policy plans at T+0 and replans at every event with
departed trips frozen and vehicles' reported return times. The checker inspects every plan; a
trip with a violation is not dispatched. Paired difference = MAVRYX − baseline per scenario;
95% CI from 10,000 bootstrap resamples of the 30 pairs.

**Metrics.** Requests fulfilled by deadline; mean and max wait from request to first arrival
for critical requests (unserved counted as waiting to the end of the drill, T+720);
critical requests never reached; requests that received nothing; unmet food (kits) and water
(litres); trips blocked by closures; checker violations; replan latency.

## 1b. Hazard rules: flood and cyclone

**Flood family** (`holdout-flood-surge`, seeds 1000-1029). Rising river (start 1.6-2.0 m,
0.15-0.35 m/h) against road elevations; a road closes when the river passes its level and its
flooded street opens as a boat-only waterway. Two boats (400 kg, 6 seats), a truck and a small
vehicle; 2-4 critical rescue surges between T+120 and T+300 in the low zones.

**Cyclone family** (`holdout-cyclone-landfall`, seeds 1000-1029). A 60-120 min no-movement
window starting at T+80-160; pre-landfall deadlines; two roads fail and 1-3 requests arrive
after it.

**Compared.** MAVRYX vs urgency-first (both obey the same hazard rules) and, for floods, an
ablation: MAVRYX with the last boat held for critical loads until T+300 vs MAVRYX without a
reserve. Same closed-loop method and paired bootstrap as section 1; worst-case critical wait is
also reported, since a reserve is meant to protect the tail.

## 2. Checker mutation test

Valid MAVRYX plans for the 30 held-out earthquake scenarios and 20 hazard scenarios (10 flood,
10 cyclone) are mutated into invalid ones (vehicle double-booked, team double-booked,
unqualified team, stock exceeded, capacity exceeded, travel faster than the road allows, road
closed after planning, large vehicle on a small-only road, allocation to an unconfirmed need,
road vehicle on a waterway, boat on a road, trip moved into a no-movement window). We report
how many the checker rejects. The mutations were written by the same team as the checker.

## 3. Report extraction

**Test set.** `backend/mavryx/data/labeled_reports.json`: 154 synthetic reports in Kannada (38),
Hindi in Devanagari (35) and romanised (34), and English (47), with a written labelling guideline in
the file. Hand-labelled by the team. They include reports with no request (resolved, negated or
"not needed"), reports with no identifiable zone, two-zone and two-need reports, explicit
low urgency, unconfirmed rumours, and amounts in the wrong unit (families, jerrycans, packets),
which must not become a quantity. **Split:** L01-L36 were written while building, so the prompt
and the rule baseline's keyword lists saw them; L37-L154 (118 reports) were written afterwards
and never used for tuning. Scores are reported on all 154 and on the 118 held out.

**Compared.** Agnes (`extract-v1`) vs a keyword-and-regex baseline.

**Scoring.** Predicted claims are paired with gold claims by zone and need type; field-level
precision, recall and F1 for zone, need type, quantity, urgency and people affected, plus the
**unsupported-claim rate** (claims whose quote is not in the report or that match no gold claim).
The Agnes run also records calls, retries, failures, median/p95 latency, tokens and cost.

**Status.** Scored live; see `results/BENCHMARK.md`. An earlier run on the first 36 reports
without JSON mode lost 1/36 (agnes-2.5-flash) and 4/36 (agnes-3.0-flash) replies to malformed
JSON, rejected safely; JSON mode and one bounded repair re-ask fixed this. In the committed run
on 154 reports, agnes-2.5-flash had 0 failures. agnes-3.0-flash lost 2 reports to free-tier rate
limits (HTTP 429) after 93 retries in total. Each figure is a single run; LLM output varies between runs.

### 3b. What extraction errors cost the plan

The held-out reports are grouped into batches of six. For each batch, MAVRYX plans on the base
network from (a) the hand labels and (b) what each extractor produced that an officer could
confirm (zone known, quote found; missing amounts filled with the officer defaults: 1 crew,
1 medical team, 50 kits, 200 litres; missing urgency = high). Both plans are scored against
the labels: a labelled need is met if planned units for a need with the same zone and type
cover it by the labelled deadline. This converts extraction F1 into planned outcomes. It uses
planned arrivals (deterministic), not the simulator, and assumes the officer confirms what the
extractor proposed without corrections, so it is the cost of extraction errors **if the
officer does not catch them**.

## 4. Failure handling (tested in `backend/tests/test_agnes.py`, `test_workflow.py`, `test_authoring.py`)

| Fault | Expected behaviour | Tested |
|---|---|---|
| HTTP 429 / 503 | Bounded exponential backoff (honours Retry-After, cap 10 s), max 3 retries | yes |
| Repeated 503 | Gives up after 3 retries; error shown; manual entry offered; call logged with retries | yes |
| HTTP 400 | No retry | yes |
| Timeout / network error | Retried, then typed error | via fault injection |
| Malformed JSON | Rejected (schema); no claims created | yes |
| Schema violation (e.g. unknown need type) | Rejected | yes |
| Invented quote | Claim flagged; cannot be confirmed | yes |
| Unknown zone, wrong unit ("families") | Field cleared and listed as officer input | yes |
| Explanation with an unsupported number or unit | Withheld; raw numbers shown | yes |
| API key missing | Visible "not configured" error; app keeps working with manual entry | yes |
| Drill authoring: out-of-range values, boats outside a flood, short landfall window | Rejected by the schema; one repair re-ask; then a clean refusal | yes |
| Drill authoring: unknown road id / quote not in the description | Blocks creation / flagged for the officer; the officer can fix the JSON | yes |

## 5. What is not evaluated yet

Repeated runs per model (each extraction figure is one live run; LLM output varies between runs).
The operator study: protocol in [USER_STUDY.md](USER_STUDY.md), not yet run. Drill authoring
quality is tested for safety (schema, ranges, quotes), not scored against labelled descriptions.
