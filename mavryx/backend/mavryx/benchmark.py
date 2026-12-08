"""Reproducible benchmark: MAVRYX vs urgency-first on paired held-out seeds, checker mutation
test, and extraction quality (rule baseline always; Agnes when a key is configured).

    python -m mavryx.benchmark                 # planning + checker + rule extraction
    python -m mavryx.benchmark --agnes         # also score Agnes extraction (needs AGNES_API_KEY)

Writes results/benchmark.json and results/BENCHMARK.md. Every number is measured by this
script; nothing is typed in by hand.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import platform
import statistics
import subprocess
import time
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import numpy as np
import ortools

from . import baseline, planner
from .agnes import AgnesClient, AgnesError
from .checker import check
from .config import load
from .extraction import extract_with_agnes, extract_with_rules, score
from .models import Allocation, Plan
from .planning import build_input
from .scenario import HELDOUT_FAMILIES, base_drill, generate
from .simulator import simulate

OUT = Path(__file__).resolve().parents[2] / "results"
SEEDS = range(1000, 1010)  # 10 seeds x 3 held-out families = 30 paired runs
METRICS = [
    ("fulfilled_on_time", "Requests fulfilled by their deadline", "higher"),
    ("mean_wait_critical_min", "Mean wait for critical requests (min; unserved counted as wait to T+720)", "lower"),
    ("critical_unserved", "Critical requests never reached", "lower"),
    ("unserved_requests", "Requests that received nothing", "lower"),
    ("unmet_food_kits", "Unmet food (kits)", "lower"),
    ("unmet_water_litres", "Unmet water (litres)", "lower"),
    ("blocked_trips", "Trips blocked by road closures", "lower"),
]


def bootstrap_ci(diffs: list[float], n: int = 10000, seed: int = 0) -> tuple[float, float]:
    a = np.asarray(diffs, dtype=float)
    rng = np.random.default_rng(seed)
    means = a[rng.integers(0, len(a), size=(n, len(a)))].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def run_planning(solver_seconds: float, workers: int) -> dict:
    rows = []
    def mavryx_policy(pi):
        return planner.plan(pi, max_seconds=solver_seconds, workers=workers)
    for fam in HELDOUT_FAMILIES:
        for seed in SEEDS:
            scn = generate(fam, seed)
            m = simulate(scn, mavryx_policy, "mavryx", seed=seed)
            b = simulate(scn, baseline.plan, "urgency_first", seed=seed)
            rows.append({"family": fam, "seed": seed, "scenario": scn.id,
                         "mavryx": {k: v for k, v in m.metrics.items() if k != "per_need"},
                         "urgency_first": {k: v for k, v in b.metrics.items() if k != "per_need"},
                         "solver_status": [p.solver_status for p in m.plans],
                         "mavryx_replan_ms": m.replan_ms, "baseline_replan_ms": b.replan_ms})
    summary = {}
    for key, label, better in METRICS:
        mv = [r["mavryx"][key] for r in rows]
        bv = [r["urgency_first"][key] for r in rows]
        d = [x - y for x, y in zip(mv, bv, strict=True)]
        lo, hi = bootstrap_ci(d)
        wins = sum((x > 0) if better == "higher" else (x < 0) for x in d)
        losses = sum((x < 0) if better == "higher" else (x > 0) for x in d)
        summary[key] = {"label": label, "better": better, "mavryx_mean": round(statistics.mean(mv), 3),
                        "baseline_mean": round(statistics.mean(bv), 3), "mean_diff": round(statistics.mean(d), 3),
                        "ci95": [round(lo, 3), round(hi, 3)], "mavryx_better": wins, "mavryx_worse": losses,
                        "ties": len(d) - wins - losses}
    losses = [{"scenario": r["scenario"],
               "on_time": [r["mavryx"]["fulfilled_on_time"], r["urgency_first"]["fulfilled_on_time"]],
               "mean_wait_critical": [r["mavryx"]["mean_wait_critical_min"], r["urgency_first"]["mean_wait_critical_min"]]}
              for r in rows if r["mavryx"]["fulfilled_on_time"] < r["urgency_first"]["fulfilled_on_time"]
              or (r["mavryx"]["mean_wait_critical_min"] or 0) > (r["urgency_first"]["mean_wait_critical_min"] or 0)]
    mr = [x for r in rows for x in r["mavryx_replan_ms"][1:]]
    br = [x for r in rows for x in r["baseline_replan_ms"][1:]]
    statuses: dict[str, int] = {}
    for r in rows:
        for s in r["solver_status"]:
            statuses[s] = statuses.get(s, 0) + 1
    return {"rows": rows, "summary": summary, "mavryx_losses": losses,
            "replan_ms": {"mavryx_median": round(statistics.median(mr), 1), "mavryx_p95": round(float(np.percentile(mr, 95)), 1),
                          "mavryx_max": round(max(mr), 1), "baseline_median": round(statistics.median(br), 2),
                          "replans": len(mr)},
            "solver_status_counts": statuses,
            "checker_violations": {"mavryx": sum(r["mavryx"]["checker_violations"] for r in rows),
                                   "urgency_first": sum(r["urgency_first"]["checker_violations"] for r in rows)}}


# ---------------------------------------------------------------- checker mutation test

def _mutations(scn, plan: Plan, pi):
    trips = [t for t in plan.trips if not t.frozen]
    out = []

    def clone():
        return plan.model_copy(deep=True)

    if len(trips) >= 2:
        p = clone()
        a, b = p.trips[0], p.trips[1]
        if a.vehicle_id != b.vehicle_id:
            dur_b = (b.arrive - b.depart, b.return_at - b.arrive)
            b.vehicle_id, b.depart = a.vehicle_id, a.depart + 1
            b.arrive, b.return_at = b.depart + dur_b[0], b.depart + sum(dur_b)
            out.append(("vehicle_double_booked", p, None))
    for t in trips:
        for a in t.allocations:
            if a.team_ids:
                need = next(n for n in pi.needs if n.id == a.need_id)
                skill = "rescue" if need.need_type == "rescue" else "medical"
                wrong = next((tm.id for tm in scn.teams if skill not in tm.skills), None)
                if wrong:
                    p = clone()
                    tt = p.trips[plan.trips.index(t)]
                    aa = next(x for x in tt.allocations if x.need_id == a.need_id)
                    old = aa.team_ids[0]
                    aa.team_ids[0] = wrong
                    tt.team_ids = [wrong if x == old else x for x in tt.team_ids]
                    out.append(("unqualified_team", p, None))
                break
        else:
            continue
        break
    cargo_trip = next((t for t in trips if t.cargo), None)
    if cargo_trip:
        sid = next(iter(cargo_trip.cargo))
        item = scn.supply(sid)
        veh = next(v for v in scn.vehicles if v.id == cargo_trip.vehicle_id)
        for name, qty in (("stock_exceeded", item.stock + 1), ("capacity_exceeded", int(veh.capacity_kg // item.kg_per_unit) + 1)):
            p = clone()
            tt = p.trips[plan.trips.index(cargo_trip)]
            a = next(x for x in tt.allocations if not x.team_ids)
            delta = qty - a.quantity
            a.quantity = qty
            tt.cargo[sid] += delta
            out.append((name, p, None))
    if trips:
        t = trips[0]
        edge = next((e for e in scn.edges if {e.a, e.b} == {t.path[0], t.path[1]}), None) if len(t.path) > 1 else None
        if edge:
            out.append(("route_closed_after_planning", clone(), {edge.id}))
        p = clone()
        tt = p.trips[plan.trips.index(t)]
        tt.arrive = tt.depart + 1
        out.append(("travel_too_fast", p, None))
        p = clone()
        p.trips[plan.trips.index(t)].allocations.append(Allocation(need_id="N-UNCONFIRMED", quantity=1))
        out.append(("unconfirmed_need", p, None))
    small_edges = {e.id for e in scn.edges if e.max_class == "small"}
    large = next((v for v in scn.vehicles if v.vclass == "large"), None)
    for t in trips:
        path_edges = [e.id for e in scn.edges for a, b in zip(t.path, t.path[1:], strict=False) if {e.a, e.b} == {a, b}]
        if large and set(path_edges) & small_edges and t.vehicle_id != large.id:
            p = clone()
            tt = p.trips[plan.trips.index(t)]
            tt.vehicle_id = large.id
            tt.depart = tt.depart + 2000  # avoid also double-booking the truck: isolate the class rule
            tt.arrive, tt.return_at = tt.arrive + 2000, tt.return_at + 2000
            out.append(("large_vehicle_on_small_road", p, None))
            break
    team_trips = [t for t in trips if t.team_ids]
    if len(team_trips) >= 2:
        p = clone()
        a, b = p.trips[plan.trips.index(team_trips[0])], p.trips[plan.trips.index(team_trips[1])]
        dup = a.team_ids[0]
        b.team_ids.append(dup)
        next(x for x in b.allocations if x.team_ids).team_ids.append(dup)
        next(x for x in b.allocations if x.team_ids).quantity += 1
        out.append(("team_double_booked", p, None))
    return out


def run_checker_mutations() -> dict:
    per_type: dict[str, dict[str, int]] = {}
    for fam in HELDOUT_FAMILIES:
        for seed in SEEDS:
            scn = generate(fam, seed)
            pi = build_input(scn)
            p = planner.plan(pi, max_seconds=5)
            assert check(scn, p).ok, "planner produced an invalid plan"
            for name, mp, extra_closed in _mutations(scn, p, pi):
                r = check(scn, mp, closed=extra_closed)
                c = per_type.setdefault(name, {"injected": 0, "caught": 0})
                c["injected"] += 1
                c["caught"] += int(not r.ok)
    inj = sum(c["injected"] for c in per_type.values())
    caught = sum(c["caught"] for c in per_type.values())
    return {"injected": inj, "caught": caught, "rate": round(caught / inj, 4) if inj else None, "per_type": per_type}


# ---------------------------------------------------------------- extraction

def run_extraction(models: list[str]) -> dict:
    data = json.loads(resources.files("mavryx.data").joinpath("labeled_reports.json").read_text())["reports"]
    scn = base_drill()
    texts, gold = [r["text"] for r in data], [r["gold"] for r in data]
    t0 = time.perf_counter()
    rules = score([extract_with_rules(scn, t) for t in texts], gold, texts)
    rules["seconds"] = round(time.perf_counter() - t0, 3)
    out = {"reports": len(data), "languages": sorted({r["lang"] for r in data}), "rules_baseline": rules,
           "agnes": None, "agnes_runs": []}
    for model in models:
        s = dataclasses.replace(load(), agnes_model=model)
        calls = []
        client = AgnesClient(s, on_call=lambda rec, calls=calls: calls.append(rec.to_dict()))
        preds, failures, per_report = [], [], []
        t0 = time.perf_counter()
        for r in data:
            try:
                recs, _ = extract_with_agnes(client, scn, r["text"])
            except AgnesError as e:
                recs = []
                failures.append({"id": r["id"], "kind": e.kind, "error": e.detail[:200]})
            preds.append(recs)
            per_report.append({"id": r["id"], "claims": [{**{k: v for k, v in c["fields"].items() if v is not None},
                                                           "quote": c["quote"], "quote_found": c["quote_found"]}
                                                          for c in recs]})
        res = score(preds, gold, texts)
        lat = [c["latency_ms"] for c in calls]
        costs = [c["cost_usd"] for c in calls if c["cost_usd"] is not None]
        res |= {"model_requested": model,
                "models_returned": sorted({c["model_returned"] for c in calls if c["model_returned"]}),
                "prompt_version": calls[0]["prompt_version"] if calls else None,
                "calls": len(calls), "failed_reports": failures, "retries": sum(c["retries"] for c in calls),
                "latency_ms_median": round(statistics.median(lat), 1) if lat else None,
                "latency_ms_p95": round(float(np.percentile(lat, 95)), 1) if lat else None,
                "tokens_in": sum(c["tokens_in"] or 0 for c in calls), "tokens_out": sum(c["tokens_out"] or 0 for c in calls),
                "cost_usd_total": round(sum(costs), 6) if costs else None,
                "cost_note": None if costs else "no per-token price configured; organisers list these models as free in rounds 1-2",
                "seconds": round(time.perf_counter() - t0, 1), "per_report": per_report}
        out["agnes_runs"].append(res)
    out["agnes"] = out["agnes_runs"][0] if out["agnes_runs"] else None
    return out


def _git() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


def to_markdown(r: dict) -> str:
    p, env = r["planning"], r["environment"]
    lines = [
        "# MAVRYX benchmark results", "",
        f"Generated {r['generated_at']} by `python -m mavryx.benchmark` (commit {env['git_commit'] or 'n/a'}). "
        "All numbers are measured on **synthetic** scenarios; they are simulation results, not field results.", "",
        "## Planning: MAVRYX (CP-SAT) vs urgency-first", "",
        f"{len(p['rows'])} paired runs: held-out families {', '.join(HELDOUT_FAMILIES)} x seeds "
        f"{SEEDS.start}-{SEEDS.stop - 1}. Same scenario, events and travel-time noise for both policies; each policy "
        "replans at every event (road closure, new request) with departed trips frozen. "
        "Difference = MAVRYX minus urgency-first; 95% CI from 10,000 paired bootstrap resamples.", "",
        "| Metric | MAVRYX mean | Urgency-first mean | Mean difference [95% CI] | MAVRYX better / worse / tie |",
        "|---|---:|---:|---:|---:|",
    ]
    for _k, s in p["summary"].items():
        lines.append(f"| {s['label']} ({s['better']} is better) | {s['mavryx_mean']} | {s['baseline_mean']} | "
                     f"{s['mean_diff']} [{s['ci95'][0]}, {s['ci95'][1]}] | {s['mavryx_better']} / {s['mavryx_worse']} / {s['ties']} |")
    rp = p["replan_ms"]
    lines += ["", f"**Replanning time after a disruption** ({rp['replans']} replans): MAVRYX median {rp['mavryx_median']} ms, "
              f"p95 {rp['mavryx_p95']} ms, max {rp['mavryx_max']} ms; urgency-first median {rp['baseline_median']} ms. "
              f"CP-SAT statuses: {p['solver_status_counts']}. Solver limit {env['solver_seconds']} s, {env['workers']} workers.",
              "", f"**Checker violations in these runs:** MAVRYX {p['checker_violations']['mavryx']}, "
              f"urgency-first {p['checker_violations']['urgency_first']}.", "",
              f"### Runs where MAVRYX did worse on on-time requests or critical wait ({len(p['mavryx_losses'])})", ""]
    if p["mavryx_losses"]:
        lines += ["| Scenario | On time (MAVRYX, baseline) | Mean critical wait (MAVRYX, baseline) |", "|---|---|---|"]
        lines += [f"| {x['scenario']} | {x['on_time']} | {x['mean_wait_critical']} |" for x in p["mavryx_losses"]]
    else:
        lines.append("None in this run.")
    c = r["checker"]
    lines += ["", "## Checker: deliberately broken plans", "",
              f"{c['injected']} invalid plans were made by mutating valid MAVRYX plans; the checker caught {c['caught']} "
              f"({c['rate']:.0%}). The mutations were written by the same team as the checker, so this shows the rules "
              "work as intended, not that every possible error is caught.", "",
              "| Mutation | Injected | Caught |", "|---|---:|---:|"]
    lines += [f"| {k} | {v['injected']} | {v['caught']} |" for k, v in sorted(c["per_type"].items())]
    e = r["extraction"]
    rb = e["rules_baseline"]
    lines += ["", "## Report extraction", "",
              f"{e['reports']} hand-labelled synthetic reports ({', '.join(e['languages'])}). Field-level scores; claims "
              "paired with labels by zone and need type. The rule baseline's keyword lists were written alongside this "
              "set, so its score is optimistic.", "",
              "| Extractor | Micro F1 | Precision | Recall | Unsupported-claim rate | zone F1 | need F1 | quantity F1 | urgency F1 | people F1 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]

    def row(name, s):
        f = s["fields"]
        return (f"| {name} | {s['micro_f1']} | {s['micro_precision']} | {s['micro_recall']} | {s['unsupported_claim_rate']} | "
                f"{f['zone_id']['f1']} | {f['need_type']['f1']} | {f['quantity']['f1']} | {f['urgency']['f1']} | "
                f"{f['people_affected']['f1']} |")
    lines.append(row("Rule baseline (keywords + regex)", rb))
    for a in e["agnes_runs"]:
        lines.append(row(f"Agnes ({a['model_requested']}, {a['prompt_version']})", a))
    for a in e["agnes_runs"]:
        lines += ["", f"**{a['model_requested']}** API use: {a['calls']} calls, {a['retries']} retries, "
                  f"{len(a['failed_reports'])} failed reports, median latency {a['latency_ms_median']} ms "
                  f"(p95 {a['latency_ms_p95']} ms), tokens in/out {a['tokens_in']}/{a['tokens_out']} "
                  f"({round((a['tokens_in'] + a['tokens_out']) / max(1, a['calls']))} per report), cost "
                  f"{a['cost_usd_total'] if a['cost_usd_total'] is not None else 'not computed'}"
                  f"{'' if a['cost_note'] is None else ' (' + a['cost_note'] + ')'}; models returned: {a['models_returned']}; "
                  f"wall time {a['seconds']} s."]
    if not e["agnes_runs"]:
        lines += ["", "**Agnes extraction was not scored in this run** (no `AGNES_API_KEY`). "
                  "Run `python -m mavryx.benchmark --agnes` with a key to add it."]
    lines += ["", "## Environment", "", "```", json.dumps(env, indent=2), "```", ""]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agnes", action="store_true", help="also score Agnes extraction (needs AGNES_API_KEY)")
    ap.add_argument("--models", default="agnes-2.5-flash,agnes-3.0-flash",
                    help="comma-separated Agnes models to score with --agnes (default: the free Flash text models)")
    ap.add_argument("--solver-seconds", type=float, default=5.0)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    res = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "environment": {"python": platform.python_version(), "ortools": ortools.__version__, "numpy": np.__version__,
                        "cpu_count": os.cpu_count(), "platform": platform.platform(), "solver_seconds": a.solver_seconds,
                        "workers": a.workers, "git_commit": _git(), "noise_sigma": 0.15},
        "planning": run_planning(a.solver_seconds, a.workers),
        "checker": run_checker_mutations(),
        "extraction": run_extraction([m.strip() for m in a.models.split(",") if m.strip()] if a.agnes else []),
    }
    res["wall_seconds"] = round(time.perf_counter() - t0, 1)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "benchmark.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    (a.out / "BENCHMARK.md").write_text(to_markdown(res))
    print(to_markdown(res))


if __name__ == "__main__":
    main()
