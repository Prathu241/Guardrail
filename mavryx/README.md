# MAVRYX

**Supervised disaster-response planning for an operations officer.** MAVRYX turns incoming field
reports (Kannada, Hindi, English) into reviewable claims with quoted evidence, and plans
**rescue crews, medical teams, food, water and vehicles** with OR-Tools CP-SAT. Every plan is
checked by an independent rule checker, compared with an urgency-first baseline on the same
inputs, and replayed in a separately written simulator. The officer edits, approves or rejects
every step.

Team **PHOTON** (CODERED'26, Track 3 Agnes AI, PS-1): Pratham Sarawad (lead), Anjalee, Prakhar Singh, Varsha R.

> **Prototype status.** Synthetic drill data only (earthquake, flood, cyclone). MAVRYX does not dispatch anything
> real; "approve" means *approve for simulation*. Results below are simulation results, not field
> results, and make no claim about lives saved.

## What works today

| Brief / PS-1 requirement | Where it is |
|---|---|
| One working officer workflow, end to end | Web UI: Drill → Reports → Plan → Replay → Evidence ([docs/DEMO.md](docs/DEMO.md)) |
| Agnes used in product functionality | Report extraction, report reconciliation, plan explanation, drill authoring ([table below](#where-agnes-is-used)) |
| Hazard-specific rules (Round 1 deck) | **Flood:** river level closes roads and opens boat-only waterways; boats as a vehicle class; optional "hold a boat in reserve". **Cyclone:** no-movement window at landfall that the planner schedules around, the checker enforces and the simulator shelters in |
| Traceable inputs, checked outputs; suggestions separated from validated results | Quote must appear in the report; Pydantic schema; unit and zone checks; claims stay *proposed* until the officer confirms; explanation numbers verified against saved results |
| User can revise, approve or reject before the next step | Edit/confirm/reject claims; resolve conflicts; edit/approve/reject plans; approval blocked while the checker reports a violation |
| Repeatable baseline comparison with a documented test set | `make benchmark`: 30 paired held-out earthquake seeds + 30 flood + 30 cyclone vs urgency-first; reserve ablation; checker mutation test; 154 hand-labelled multilingual reports (118 held out from tuning); cost of extraction errors to the plan ([docs/EVALUATION.md](docs/EVALUATION.md), [results/BENCHMARK.md](results/BENCHMARK.md)) |
| Quality plus time, API usage and cost | Benchmark reports replan latency; every Agnes call logs model, prompt version, latency, retries, tokens, cost |
| Invalid inputs and API failure handling | Bounded retries on 429/5xx; malformed or invented output rejected; manual entry fallback; fault injection in the UI to demonstrate it |
| Keys server-side | `AGNES_API_KEY` is read only by the backend from the environment / `.env` (git-ignored) |

## Where Agnes is used

Agnes is called through its OpenAI-compatible chat-completions API (`AGNES_BASE_URL`,
default `https://apihub.agnes-ai.com/v1`). The model is set by `AGNES_MODEL`. We use only the free
Flash text models: default **`agnes-2.5-flash`** (most accurate in our test), or `agnes-3.0-flash`
(about 4x faster, less accurate). Structured calls use JSON mode and allow one repair re-ask. The requested and the
returned model ID and the prompt version are recorded on **every** call (Evidence tab, SQLite
`agnes_calls`, drill export).

| Feature | Agnes model | Prompt version | What Agnes produces | Deterministic check before use | If the check or the API fails |
|---|---|---|---|---|---|
| Report extraction | `AGNES_MODEL` | `extract-v1` | zone, need type, quantity + unit, urgency, time, people, **exact quote**, English gloss | JSON parse → Pydantic schema → quote must be a substring of the report → zone must exist → unit must match the need (40 *families* is not 40 *kits*) → missing fields listed | Claim cannot be confirmed; report shows the error and offers reviewed manual entry |
| Reconciliation | `AGNES_MODEL` | `reconcile-v1` | proposed duplicate/conflict links between claims | IDs must exist and come from different reports; mismatched zone/type is downgraded to a conflict for the officer. A rule pass always runs too | Rule pass only; unresolved conflicts block confirmation |
| Plan explanation | `AGNES_MODEL` | `explain-v1` | plain-language summary of a saved replay | Every number must match a number in the saved results **with a compatible unit** | Explanation withheld; raw numbers shown |
| Drill authoring | `AGNES_MODEL` | `author-v1` | a drill specification from the officer's description: resources, stock, needs, timed closures, landfall window, each need with a quote | Closed schema on a built-in network (no invented map); every count and amount range-checked; road ids must exist; quotes checked against the description; officer reviews and can edit the JSON | Draft refused with the reason; officer starts from a built-in drill |

**Not Agnes:** planning (OR-Tools CP-SAT), the rule checker, the baseline, the simulator and all
scoring are deterministic Python. The rule-based extractor is only a baseline and a labelled
"rule-based draft"; it is never presented as Agnes output.

## Architecture

```
 field report ──► Agnes extract ──► schema + quote + unit checks ──► officer review ──► confirmed needs
 (kn / hi / en)        │                                             (edit/confirm/reject,
                       └─► Agnes reconcile + rule pass ─► conflicts ─► resolve)
                                                                            │
 drill state (teams, stock, vehicles, roads, clock) ────────────────────────┤
                                                                            ▼
                            CP-SAT planner ──┐                  urgency-first baseline ──┐
                                             ▼                                           ▼
                                     rule checker (independent) ───► officer: edit / approve / reject
                                                                            │ approve for simulation
                                                                            ▼
                        simulator (separate code): edge-by-edge replay, travel noise, road closures, reroutes
                                                                            │
                                                     Agnes explain ──► number check ──► shown or withheld
 SQLite: drills, reports, claims, conflicts, plans, decisions (audit log), replays, Agnes calls
```

| Part | Technology | Code |
|---|---|---|
| Officer interface | React, TypeScript, Leaflet (synthetic grid, no map tiles) | `frontend/src` |
| Backend | Python, FastAPI, Pydantic | `backend/mavryx/api.py`, `service.py` |
| Records | SQLite | `backend/mavryx/store.py` |
| Planner | Google OR-Tools CP-SAT | `backend/mavryx/planner.py` |
| Baseline | Urgency-first heuristic, same rules | `backend/mavryx/baseline.py` |
| Rule checker | Independent of planner and routing code | `backend/mavryx/checker.py` |
| Simulator | Python, NumPy; seeded | `backend/mavryx/simulator.py` |
| Hazards | Flood water level → closures/waterways; cyclone halts; seeded families | `backend/mavryx/hazards.py` |
| Agnes | httpx, bounded retries | `backend/mavryx/agnes.py`, `extraction.py`, `reconcile.py`, `explain.py`, `authoring.py` |
| Packaging, tests | Docker Compose, Pytest, GitHub Actions | `Dockerfile`, `backend/tests`, `.github/workflows/mavryx.yml` |

### Rules the planner enforces and the checker re-verifies

No vehicle or team is double-booked · teams have the required skill · cargo ≤ stock left ·
cargo ≤ vehicle capacity (kg) · people ≤ seats · routes use only open roads, small-only
roads only with small vehicles, waterways only with boats and roads never with boats · no
trip overlaps a no-movement window · a vehicle held in reserve carries only critical loads
until its release time · arrival = departure + shortest open travel time · deadlines
tracked (late is reported, not hidden) · unmet needs listed with a reason · replanning keeps
trips that have already departed (their teams, stock and vehicle time are spent) · only
confirmed needs can be planned.

## Run it

### Docker (one command)

```bash
cp .env.example .env        # put your Agnes key in .env (never commit it)
docker compose up --build   # http://localhost:8000
docker compose run --rm benchmark   # writes results/benchmark.json and results/BENCHMARK.md
```

### Local

Requires Python 3.11+ and Node 20+.

```bash
make install     # pip install -e backend[dev]; npm ci
make serve       # builds the UI, serves UI + API on http://127.0.0.1:8000 (API docs at /docs)
make test        # 58 tests: planner, checker, simulator, hazards, Agnes client (scripted server), authoring, workflow API
make benchmark   # planning + checker + rule-baseline extraction (no key needed)
make benchmark-agnes   # adds live Agnes extraction scoring for agnes-2.5-flash and agnes-3.0-flash (needs AGNES_API_KEY; ~25 min)
```

Without a key the app still runs: Agnes calls fail visibly ("not configured"), and the
officer uses manual entry or the rule-based draft. **Use a key for the real demo.**

Configuration (`.env`): `AGNES_API_KEY`, `AGNES_BASE_URL`, `AGNES_MODEL`, `AGNES_TIMEOUT_S`,
`AGNES_MAX_RETRIES` (default 3), `AGNES_JSON_MODE` (default on), `AGNES_PRICE_IN_PER_MTOK` / `AGNES_PRICE_OUT_PER_MTOK` (to report
cost; check live Agnes pricing), `MAVRYX_DB`, `MAVRYX_SOLVER_SECONDS` (default 5).

## Results so far

From [results/BENCHMARK.md](results/BENCHMARK.md) (reproducible: `make benchmark`; 30 paired
runs on three held-out synthetic earthquake families; both policies replan at every event):

- **Requests met by their deadline:** MAVRYX 5.1 vs urgency-first 3.8 per scenario; mean paired
  difference +1.3 [95% CI 0.8, 2.0]. MAVRYX better in 17 runs, worse in 1, tied in 12.
- **Waiting time for critical requests:** lower on average, but the 95% CI crosses zero, so this
  is **not shown** yet. MAVRYX is worse on this measure in several runs (listed in the results),
  because its objective trades a few minutes on one critical request for more requests on time.
- **Requests that received nothing:** fewer with MAVRYX (CI excludes zero).
- **Checker:** 0 violations in all 60 closed-loop runs; caught 254 of 254 deliberately broken plans
  (mutations written by us, so this shows the rules work as intended, not completeness).
- **Replanning after a disruption:** median ~12 ms, max ~0.1 s (CP-SAT proved optimal every time).
- **Agnes extraction** (live API, 36 hand-labelled reports in Kannada, Hindi and English, field-level micro-F1):
  `agnes-2.5-flash` **0.91**, `agnes-3.0-flash` 0.86, keyword/regex baseline 0.85 (optimistic, see
  limitations). Both models: 0 failed reports, unsupported-claim rate ≈ 0.03. `agnes-2.5-flash` is more
  accurate (zone and need type 1.00) but slower (median 5.5 s per report vs 1.2 s, ~1,700 vs ~720 tokens).
  **Urgency is the weakest field** (F1 0.69 / 0.55), which is why the officer reviews it.
- **Failure fix found by the benchmark:** without JSON mode, 1 of 36 (2.5-flash) and 4 of 36
  (3.0-flash) replies were malformed JSON. They were rejected safely, but lost. With
  `response_format: json_object` plus at most one repair re-ask, both models had 0 failures.
  The agnes-3.0-flash run hit 16 rate-limit/server retries, all absorbed by the bounded backoff.
- **Cost:** both models are free in CODERED'26 rounds 1-2 (per the organisers); token counts are
  recorded so cost can be computed by setting `AGNES_PRICE_*`.

Exact figures change only when the code or scenario families change; see the committed
`results/benchmark.json` for every run, seed and metric.

## Limitations and known failures

- **Synthetic only.** Earthquake, flood and cyclone drills on a synthetic grid; no real geography, people or incidents.
  The flood model is a river-level timeline against road elevations, not a hydrological model.
- **Small, team-written test set.** 36 labelled reports (target in the proposal: 150+); one run per
  model, and LLM output varies between runs (we saw about ±0.05 F1 between two runs), so treat
  model differences of that size as noise. The rule baseline's keywords were written alongside the
  set, so its score is optimistic.
- **Simplified operations model.** One depot; each trip is depot → one zone → depot; a team
  serves one need per plan and is not redeployed after finishing; unloading and drop-off times
  are fixed; travel noise is log-normal (σ = 0.15) per road per hour.
- **Objective weights are hand-set** (urgency weights 10/5/2/1; on-time units weigh more than
  late units; a small penalty on arrival times). Different weights change the trade-offs above.
- **In the interactive drill,** trips that departed before the clock are assumed to have left as
  planned; the closed-loop benchmark uses the simulator's observed times instead.
- **Not yet done:** demand forecasting and a true two-stage (stochastic) planner from the Round 1
  deck; the reserve option is a fixed hold set by the officer, not optimised under uncertainty.
  Multi-depot. The operator study is designed ([docs/USER_STUDY.md](docs/USER_STUDY.md)) but not run.
- **Docker image** is built and smoke-tested in CI; it was not built in the authoring environment.

## Repository layout

```
mavryx/
  backend/mavryx/     API, workflow, planner, baseline, checker, simulator, hazards, Agnes client, authoring, benchmark
  backend/mavryx/data demo_reports.json (drill reports), labeled_reports.json (evaluation set)
  backend/tests/      pytest suite (no network; Agnes is a scripted fake in tests)
  frontend/src/       React + TypeScript + Leaflet officer interface
  results/            benchmark.json, BENCHMARK.md (generated)
  docs/               DEMO.md (walkthrough), EVALUATION.md (test case and method), USER_STUDY.md (operator study protocol)
```

All code here is an original build for CODERED'26. Open-source dependencies are used under their
licences (FastAPI, Pydantic, OR-Tools, NumPy, httpx, React, Leaflet, Vite).
