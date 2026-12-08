# Operator study protocol (planned, not yet run)

The benchmark measures plans made by software. This protocol measures what matters for a
supervised tool: whether an officer, **using** MAVRYX, reaches a sound plan faster and with
fewer errors than with their usual tools. It has **not been run yet**; no results are claimed.

## Question

For a trained operations user handling a synthetic drill, does MAVRYX (Agnes extraction +
CP-SAT plan + checker) change (1) time to an approved plan, (2) plan quality under the same
simulated world, and (3) errors that reach the plan (unsupported claims, rule violations),
compared with a spreadsheet and a printed map?

## Participants

4–8 people with emergency-operations or logistics experience (district control-room staff,
NDRF/SDRF trainees, or, as a stated weaker proxy, logistics students). Voluntary, informed
consent, no personal data collected beyond role and years of experience. Synthetic data only;
nothing is dispatched.

## Design

Within-subject, two conditions, counterbalanced (half start with each):

| Condition | Tools |
|---|---|
| **Usual practice** | The same reports as text, a spreadsheet template (needs, teams, stock, vehicles), the drill map printed with travel times |
| **MAVRYX** | The web app with Agnes on (`agnes-2.5-flash`, free tier) |

Each participant does one **flood** drill and one **cyclone** drill (hazard is crossed with
condition across participants, so no one sees the same drill twice). Drills are the built-in
`flood` and `cyclone` scenarios with their demo reports, plus one disruption each (the flood
surge at T+160, the post-landfall reports at T+195/200). 25 minutes per drill, 10-minute
training on MAVRYX before its condition.

## Tasks (same in both conditions)

1. Read the incoming reports (Kannada, Hindi, English) and record the confirmed needs.
2. Make and approve a plan at T+0.
3. Apply the disruption (clock advance), update needs, replan, approve.

## Measures

| Measure | How | Source |
|---|---|---|
| Time to first approved plan, time to approved replan | Server timestamps of `drill_created`, `plans_generated`, `plan_approved` | MAVRYX: `python -m mavryx.study mavryx.db`; usual practice: observer stopwatch with the same start/stop events |
| Plan quality | Replay the approved plan in the MAVRYX simulator (same seed for both conditions): requests met by deadline, critical wait, unmet units | Usual-practice plans are entered into MAVRYX as an officer edit after the session, by the facilitator, without changes |
| Rule violations | Run the MAVRYX checker on every approved plan (double-booking, stock, capacity, seats, closed roads, halt window, boats on roads) | Checker output |
| Extraction errors that reached the plan | Confirmed needs compared with the hand labels of the drill reports: wrong zone/type/amount, invented needs, missed needs | Labels in `demo_reports.json` scenario script |
| Officer interventions | Claims edited/rejected, conflicts resolved, plan edits, rejected plans | `mavryx.study` columns |
| Workload and usability | NASA-TLX (raw) after each drill; SUS after the MAVRYX condition | Paper forms |
| Trust calibration | After each MAVRYX drill: "Which Agnes outputs did you change, and why?" (open answer) | Facilitator notes |

## Scoring rubric for plan quality (applied identically to both conditions)

| Score | Meaning |
|---|---|
| 0 | Plan violates a hard rule (checker violation) or sends a vehicle where it cannot go |
| 1 | Valid, but a critical request is left unserved while a qualified team and a route were free |
| 2 | Valid; all critical requests served; some supply requests late that a reordering could have met |
| 3 | Valid; simulated outcome within 1 request (on time) of the MAVRYX optimum for that drill and seed |

Two raters score independently from the replay output; disagreements are resolved by
discussion and the agreement rate is reported.

## Analysis

With 4–8 people this is descriptive. Report per-participant paired differences (MAVRYX − usual) for time, quality score and
violations, the median and range, and every case where the usual practice did better. No
significance claims. Report Agnes API use during the sessions (calls, retries, failures,
latency, tokens) from the Evidence tab.

## Threats to validity

Learning across drills (mitigated by counterbalancing and different hazards); proxy
participants; facilitator entering usual-practice plans into MAVRYX (done verbatim, logged as
`plan_edited` with a note); the MAVRYX training session; the drills were written by the team.
