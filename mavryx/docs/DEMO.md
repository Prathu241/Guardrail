# Demo walkthrough (about 6 minutes)

One end-to-end drill, in the order of the build brief. Start with `make serve` (or
`docker compose up --build`) and a valid `AGNES_API_KEY` in `.env`. If live Agnes generation is
slow on the day, a labelled recording of an actual run is acceptable; say so on screen.

Before starting: header shows **Agnes: agnes-2.5-flash** (green). Fault injection: **none**.
Click **New base drill**.

| # | Step | Where | What to show |
|---|---|---|---|
| 1 | Open the scenario | **Drill** | Teams (3 rescue crews, 1 medical team), stock (150 food kits, 1500 L water), vehicles (truck, small vehicle), roads on the map: the orange dotted Hill lane to Zone C is small-vehicle only. Zone B food and Zone C water are already confirmed. |
| 2 | Multilingual report → Agnes | **Reports** | Load *Kannada: building collapse in Zone A* → **Add report and extract with Agnes**. Two claims (rescue, medical), each with its quote highlighted in the report and an English gloss. Point out "Officer input needed: quantity": the report says 12 people, not how many crews. |
| 3 | Conflicting report | **Reports** | Load *Hindi: same collapse, different headcount* → extract → **Check duplicates / conflicts**. The rescue claims conflict (12 vs 5 people). **Confirm** is refused while the conflict is open. Choose **keep this one** on the claim you trust (or **Both are separate incidents**); set quantities (2 crews, 1 medical team) → **Save edits** → **Confirm as need**. |
| 4 | Generate a plan | **Plan** | **Generate plan**. Trips, teams, cargo; every need with covered / late / partial / unmet and a reason; green checker banner. The map draws each vehicle's route. |
| 5 | Compare with urgency-first | **Plan** | The comparison table uses the same inputs. Open "Show the urgency_first plan". Then **Evidence → Benchmark** for the 30-seed paired result, including the runs where MAVRYX is worse. |
| 6 | Disruption and replan | **Plan → Approve for simulation**, then **Drill → Advance** to T+45 | The old market bridge (E3) closes (red dashed on the map). **Plan → Replan now**: departed trips are kept and greyed; Zone B is now reached via the ring road. Advance to T+60: an incoming Hinglish report (injured child at the shelter) appears in **Reports**; extract, confirm (quantity 1), replan. The only medical team is already at Zone A, so the plan shows the shelter request **unmet** with the reason. |
| 7 | Agnes failure and fallback | Header **Fault injection** | Set `http_503` → extract any report: 3 bounded retries, then the error and **Open manual entry**. Set `bad_quote` → the claim shows "✗ Quote NOT in report" and cannot be confirmed. Set `malformed_json` → rejected by the schema. Set back to `none`. Every attempt is in **Evidence → Agnes calls** (status, retries, HTTP code, fault label). |
| 8 | Edit, approve, replay | **Plan → Edit plan** | Change a departure so the truck is double-booked → **Check edited plan**: violation listed, approval disabled. Approve the valid plan → **Replay → Simulate approved plan**: metrics for the approved plan and the urgency-first plan under the same seed, the event timeline (closures, reroutes), per-request outcomes. **Draft with Agnes** writes an explanation; its numbers are checked and it is withheld if any is unsupported. **Export replay data (JSON)** downloads everything, including the decision log. |

## Hazard rules (about 2 more minutes)

| # | Step | What to show |
|---|---|---|
| 9 | Header: pick **flood** → **New drill** | River level on the map; the river road and village link are already under water (red dashed) and their waterways are blue. **Drill** lists which roads flood at which level. Zone C is reachable only by boat. **Plan → Generate**: boats carry the village's rescue crew and water; the truck takes food to the camp by road. |
| 10 | **Drill → Advance** to T+160 | Kaveri Nagar's main road floods at T+75 (river 2.1 m); the rooftop report arrives in Hinglish. Extract, confirm, replan: the rescue goes by boat. Try **Hold in reserve: Rescue boat 2** and compare. Say what the benchmark found: a fixed reserve gave no average gain over replanning; it is a what-if, not a recommendation. |
| 11 | Header: pick **cyclone** → **New drill**, advance to T+130 | Red banner: **NO MOVEMENT until T+190**. Replan: every trip departs at T+190 or later, and the stock that missed the pre-landfall deadline is reported late with the reason. In **Edit plan**, move a departure into the window: the checker raises `HALT_WINDOW` and approval is disabled. |
| 12 | **Drill → Describe a new drill** | Type a short exercise description → **Draft with Agnes**. Show the range-checked draft, the quote check, edit a value in the JSON, **Create this drill**. |

## Talking points

* Agnes proposes; deterministic code decides what is trusted; the officer decides what happens.
* Nothing Agnes says reaches the planner without a quote found in the report and an officer confirmation.
* The checker and the simulator are separate from the planner, so a planner bug is caught, not repeated.
* Results are synthetic simulations; MAVRYX loses some runs and we show them.
