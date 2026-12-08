# MAVRYX benchmark results

Generated 2026-12-08T07:37:43+00:00 by `python -m mavryx.benchmark` (commit 5598dcd). All numbers are measured on **synthetic** scenarios; they are simulation results, not field results.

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

**Replanning time after a disruption** (100 replans): MAVRYX median 11.6 ms, p95 57.7 ms, max 101.9 ms; urgency-first median 0.08 ms. CP-SAT statuses: {'OPTIMAL': 130}. Solver limit 5.0 s, 1 workers.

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

## Checker: deliberately broken plans

254 invalid plans were made by mutating valid MAVRYX plans; the checker caught 254 (100%). The mutations were written by the same team as the checker, so this shows the rules work as intended, not that every possible error is caught.

| Mutation | Injected | Caught |
|---|---:|---:|
| capacity_exceeded | 29 | 29 |
| large_vehicle_on_small_road | 20 | 20 |
| route_closed_after_planning | 30 | 30 |
| stock_exceeded | 29 | 29 |
| team_double_booked | 26 | 26 |
| travel_too_fast | 30 | 30 |
| unconfirmed_need | 30 | 30 |
| unqualified_team | 30 | 30 |
| vehicle_double_booked | 30 | 30 |

## Report extraction

36 hand-labelled synthetic reports (en, hi, hi-Latn, kn). Field-level scores; claims paired with labels by zone and need type. The rule baseline's keyword lists were written alongside this set, so its score is optimistic.

| Extractor | Micro F1 | Precision | Recall | Unsupported-claim rate | zone F1 | need F1 | quantity F1 | urgency F1 | people F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Rule baseline (keywords + regex) | 0.848 | 0.965 | 0.757 | 0.027 | 0.973 | 0.973 | 0.64 | 0.7 | 0.667 |

**Agnes extraction was not scored in this run** (no `AGNES_API_KEY`). Run `python -m mavryx.benchmark --agnes` with a key to add it.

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
  "git_commit": "5598dcd",
  "noise_sigma": 0.15
}
```
