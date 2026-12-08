# Reproducible test case

Run: `make benchmark` (add `make benchmark-agnes` with a key). Output: `results/benchmark.json`
(every run, seed and metric) and `results/BENCHMARK.md` (tables). Runtime ≈ 20 s on a laptop CPU.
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

## 2. Checker mutation test

Valid MAVRYX plans for the 30 held-out scenarios are mutated into invalid ones (vehicle
double-booked, team double-booked, unqualified team, stock exceeded, capacity exceeded, travel
faster than the road allows, road closed after planning, large vehicle on a small-only road,
allocation to an unconfirmed need). We report how many the checker rejects. The mutations were
written by the same team as the checker.

## 3. Report extraction

**Test set.** `backend/mavryx/data/labeled_reports.json`: 36 synthetic reports in Kannada,
Hindi (Devanagari and romanised) and English, with a written labelling guideline in the file
(including three reports with no request, which should yield no claim). Hand-labelled by the team.

**Compared.** Agnes (`extract-v1`) vs a keyword-and-regex baseline.

**Scoring.** Predicted claims are paired with gold claims by zone and need type; field-level
precision, recall and F1 for zone, need type, quantity, urgency and people affected, plus the
**unsupported-claim rate** (claims whose quote is not in the report or that match no gold claim).
The Agnes run also records calls, retries, failures, median/p95 latency, tokens and cost.

**Status.** Scored live; see `results/BENCHMARK.md`. Two runs were made. The first, without
JSON mode, lost 1/36 (agnes-2.5-flash) and 4/36 (agnes-3.0-flash) reports to malformed JSON, which
was rejected safely. JSON mode and one bounded repair re-ask were added. The second run, which is the
committed one, had 0 failures for both models. Each figure is a single run; LLM output varies
between runs.

## 4. Failure handling (tested in `backend/tests/test_agnes.py`, `test_workflow.py`)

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

## 5. What is not evaluated yet

A larger labelled set (150+) and repeated runs per model; running the planner on Agnes-extracted vs gold inputs;
an operator study (spreadsheet vs MAVRYX, counterbalanced); flood and cyclone scenarios.
