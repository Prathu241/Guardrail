# MAVRYX benchmark results

Generated 2026-12-08T15:23:06+00:00 by `python -m mavryx.benchmark` (commit 1240a01). All numbers are measured on **synthetic** scenarios; they are simulation results, not field results.

## Planning: MAVRYX (CP-SAT) vs urgency-first

30 paired runs: held-out families holdout-sparse-fleet, holdout-many-zones, holdout-late-surge x seeds 1000-1009. Same scenario, events and travel-time noise for both policies; each policy replans at every event (road closure, new request) with departed trips frozen. Difference = MAVRYX minus urgency-first; 95% CI from 10,000 paired bootstrap resamples.

| Metric | MAVRYX mean | Urgency-first mean | Mean difference [95% CI] | MAVRYX better / worse / tie |
|---|---:|---:|---:|---:|
| Requests fulfilled by their deadline (higher is better) | 5.1 | 3.767 | 1.333 [0.767, 1.967] | 17 / 1 / 12 |
| Mean wait for critical requests (min; unserved counted as wait to T+720) (lower is better) | 215.016 | 236.772 | -21.756 [-53.923, 10.365] | 17 / 5 / 8 |
| Critical requests never reached (lower is better) | 1.1 | 1.2 | -0.1 [-0.3, 0.1] | 6 / 3 / 21 |
| Requests that received nothing (lower is better) | 1.6 | 1.867 | -0.267 [-0.467, -0.1] | 7 / 0 / 23 |
| Unmet food (kits) (lower is better) | 19.6 | 21.567 | -1.967 [-11.0, 5.1] | 1 / 1 / 28 |
| Unmet water (litres) (lower is better) | 59.1 | 69.1 | -10 [-30.0, 0.0] | 1 / 0 / 29 |
| Trips blocked by road closures (lower is better) | 0.033 | 0 | 0.033 [0.0, 0.1] | 0 / 1 / 29 |

**Replanning time after a disruption** (100 replans): MAVRYX median 12.9 ms, p95 59.3 ms, max 105.4 ms; urgency-first median 0.09 ms. CP-SAT statuses: {'OPTIMAL': 130}. Solver limit 5.0 s, 1 workers.

**Checker violations in these runs:** MAVRYX 0, urgency-first 0.

### Runs where MAVRYX did worse on on-time requests or critical wait (6)

| Scenario | On time (MAVRYX, baseline) | Mean critical wait (MAVRYX, baseline) |
|---|---|---|
| eq-holdout-sparse-fleet-1004 | [5, 2] | [222.0, 183.5] |
| eq-holdout-sparse-fleet-1005 | [4, 3] | [247.5, 206.5] |
| eq-holdout-sparse-fleet-1007 | [5, 3] | [291.0, 86.0] |
| eq-holdout-many-zones-1008 | [5, 6] | [44.0, 44.0] |
| eq-holdout-late-surge-1006 | [7, 4] | [392.25, 243.75] |
| eq-holdout-late-surge-1008 | [6, 5] | [238.0, 103.0] |

## Hazard rules: flood and cyclone

Same closed-loop simulator, held-out hazard families, 30 paired seeds each (1000-1029). Difference = first policy minus second; 95% paired bootstrap CI. Worst-case critical wait counts an unserved critical request as waiting until T+720.

### Flood (holdout-flood-surge): rising river turns roads into boat-only waterways; 2-4 late critical rescue surges

**MAVRYX vs urgency-first**

| Metric | MAVRYX | Urgency-first | Difference [95% CI] | MAVRYX better / worse / tie |
|---|---:|---:|---:|---:|
| Requests fulfilled by their deadline (higher is better) | 5.6 | 5 | 0.6 [0.4, 0.833] | 16 / 0 / 14 |
| Mean wait for critical requests (min) (lower is better) | 64.125 | 72.288 | -8.163 [-13.581, -3.619] | 17 / 3 / 10 |
| Worst critical wait in the run (min) (lower is better) | 158.733 | 180.833 | -22.1 [-44.0, -4.433] | 12 / 4 / 14 |
| Critical requests never reached (lower is better) | 0.2 | 0.233 | -0.033 [-0.1, 0.0] | 1 / 0 / 29 |
| Requests that received nothing (lower is better) | 0.267 | 0.3 | -0.033 [-0.1, 0.0] | 1 / 0 / 29 |

**Ablation: hold the last boat for critical loads until T+300 vs no reserve**

| Metric | MAVRYX + reserve | MAVRYX | Difference [95% CI] | MAVRYX + reserve better / worse / tie |
|---|---:|---:|---:|---:|
| Requests fulfilled by their deadline (higher is better) | 5.533 | 5.6 | -0.067 [-0.167, 0.0] | 0 / 2 / 28 |
| Mean wait for critical requests (min) (lower is better) | 64.214 | 64.125 | 0.088 [-0.972, 1.06] | 2 / 4 / 24 |
| Worst critical wait in the run (min) (lower is better) | 157.7 | 158.733 | -1.033 [-4.6, 1.701] | 2 / 4 / 24 |
| Critical requests never reached (lower is better) | 0.2 | 0.2 | 0 [0.0, 0.0] | 0 / 0 / 30 |
| Requests that received nothing (lower is better) | 0.267 | 0.267 | 0 [0.0, 0.0] | 0 / 0 / 30 |

Checker violations: {'mavryx': 0, 'urgency_first': 0, 'mavryx_reserve': 0}.

### Cyclone (holdout-cyclone-landfall): 60-120 min no-movement window at landfall, damage and new requests after it

**MAVRYX vs urgency-first**

| Metric | MAVRYX | Urgency-first | Difference [95% CI] | MAVRYX better / worse / tie |
|---|---:|---:|---:|---:|
| Requests fulfilled by their deadline (higher is better) | 3.233 | 1.4 | 1.833 [1.467, 2.2] | 27 / 0 / 3 |
| Mean wait for critical requests (min) (lower is better) | 188.033 | 239.296 | -51.263 [-79.486, -27.988] | 18 / 1 / 11 |
| Worst critical wait in the run (min) (lower is better) | 350.0 | 406.733 | -56.733 [-114.434, -13.1] | 6 / 0 / 24 |
| Critical requests never reached (lower is better) | 0.767 | 0.867 | -0.1 [-0.233, 0.0] | 3 / 0 / 27 |
| Requests that received nothing (lower is better) | 1.5 | 1.567 | -0.067 [-0.167, 0.0] | 2 / 0 / 28 |

Checker violations: {'mavryx': 0, 'urgency_first': 0}. Vehicles that had to shelter in place because travel noise pushed them into the window: {'mavryx': 0, 'urgency_first': 0}.


## Checker: deliberately broken plans

459 invalid plans were made by mutating valid MAVRYX plans; the checker caught 459 (100%). The mutations were written by the same team as the checker, so this shows the rules work as intended, not that every possible error is caught.

| Mutation | Injected | Caught |
|---|---:|---:|
| boat_on_road | 24 | 24 |
| capacity_exceeded | 49 | 49 |
| large_vehicle_on_small_road | 20 | 20 |
| moves_during_halt | 10 | 10 |
| road_vehicle_on_waterway | 15 | 15 |
| route_closed_after_planning | 50 | 50 |
| stock_exceeded | 49 | 49 |
| team_double_booked | 42 | 42 |
| travel_too_fast | 50 | 50 |
| unconfirmed_need | 50 | 50 |
| unqualified_team | 50 | 50 |
| vehicle_double_booked | 50 | 50 |

## Report extraction

154 hand-labelled synthetic reports (en, hi, hi-Latn, kn). Field-level scores; claims paired with labels by zone and need type. The first 36 were written while building, so the rule baseline's keyword lists and the prompt saw them; the other 118 were added later and never used for tuning: the held-out rows are the fairer comparison.

| Extractor | Micro F1 | Precision | Recall | Unsupported-claim rate | zone F1 | need F1 | quantity F1 | urgency F1 | people F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Rule baseline (keywords + regex), all | 0.752 | 0.884 | 0.654 | 0.095 | 0.852 | 0.881 | 0.705 | 0.552 | 0.591 |
| Agnes (agnes-2.5-flash, extract-v1), all | 0.899 | 0.912 | 0.886 | 0.032 | 0.993 | 0.997 | 0.947 | 0.676 | 0.875 |
| Agnes (agnes-3.0-flash, extract-v1), all | 0.875 | 0.893 | 0.859 | 0.063 | 0.973 | 0.981 | 0.947 | 0.608 | 0.887 |
| Rule baseline, held-out only | 0.719 | 0.855 | 0.62 | 0.118 | 0.808 | 0.851 | 0.725 | 0.503 | 0.563 |
| Agnes (agnes-2.5-flash), held-out only | 0.899 | 0.913 | 0.886 | 0.042 | 0.991 | 0.996 | 0.949 | 0.692 | 0.842 |
| Agnes (agnes-3.0-flash), held-out only | 0.879 | 0.905 | 0.854 | 0.042 | 0.977 | 0.987 | 0.949 | 0.618 | 0.867 |

**agnes-2.5-flash** API use: 156 calls, 0 retries, 0 failed reports, median latency 5094.9 ms (p95 12738.4 ms), tokens in/out 129676/129908 (1664 per report), cost not computed (no per-token price configured; organisers list these models as free in rounds 1-2); models returned: ['agnes-2.5-flash']; wall time 922.8 s.

**agnes-3.0-flash** API use: 157 calls, 93 retries, 2 failed reports, median latency 1425.4 ms (p95 9554.5 ms), tokens in/out 92493/20844 (722 per report), cost not computed (no per-token price configured; organisers list these models as free in rounds 1-2); models returned: ['agnes-3.0-flash']; wall time 496.8 s.

### What extraction errors cost the plan

118 held-out reports in 20 batches of 6. For each batch MAVRYX plans from (a) the hand labels and (b) what each extractor produced and an officer could confirm (zone known, quote found; missing amounts filled with the officer defaults {'rescue': 1, 'medical': 1, 'food': 50, 'water': 200}). Both plans are scored against the labels.

| Needs from | Labelled needs met by deadline | Critical needs met | Mean share of each need met | Planned needs that earned no credit (wrong or late) |
|---|---:|---:|---:|---:|
| gold | 97/110 (88%) | 36/45 | 0.883 | 2 |
| rules | 62/110 (56%) | 24/45 | 0.621 | 10 |
| agnes:agnes-2.5-flash | 91/110 (83%) | 35/45 | 0.848 | 2 |
| agnes:agnes-3.0-flash | 93/110 (84%) | 35/45 | 0.854 | 3 |

## Environment

```
{
  "python": "3.13.18",
  "ortools": "9.15.6755",
  "numpy": "2.5.3",
  "cpu_count": 4,
  "platform": "Linux-6.18.44-fc-v1362-x86_64-with-glibc2.39",
  "solver_seconds": 5.0,
  "workers": 1,
  "git_commit": "1240a01",
  "noise_sigma": 0.15
}
```
