"""MAVRYX coordinated planner: OR-Tools CP-SAT.

Each vehicle gets up to K round trips (depot -> one zone -> depot). A trip can carry
several teams and several supply loads for needs in that zone. The model enforces:

* a vehicle's trips do not overlap and start after it is free;
* each team is assigned at most once, only to needs that require a skill it has;
* teams fit in the vehicle's seats and cargo fits in its capacity (kg);
* total cargo never exceeds stock left;
* a trip only goes to a zone reachable on open roads for that vehicle class;
* arrival = departure + travel time on the shortest open path;
* no trip overlaps a no-movement window (cyclone landfall halts);
* optionally (reserve policy), a held vehicle carries only critical needs before a set minute,
  so it is idle when a surge of critical requests arrives.

It maximises urgency-weighted units delivered by their deadlines (late units count for
less) and, secondarily, gets critical help there sooner.
"""

from __future__ import annotations

import time

from ortools.sat.python import cp_model

from .models import NEED_SKILL, NEED_SUPPLY, URGENCY_WEIGHT, Allocation, Plan, Trip
from .planning import PlanningInput, evaluate

KG_SCALE = 10  # kg are scaled to integers for CP-SAT


def plan(pi: PlanningInput, max_seconds: float = 5.0, slots: int = 4, workers: int = 1,
         reserve: dict[str, int] | None = None) -> Plan:
    """workers=1 keeps results reproducible (multi-worker search breaks ties differently run to run).

    reserve: {vehicle_id: until_minute}. Before `until`, that vehicle may only depart on trips
    that serve critical needs alone.
    """
    reserve = {vid: until for vid, until in (reserve or {}).items() if until > pi.now}
    t0 = time.perf_counter()
    scn = pi.scenario
    H = scn.horizon
    m = cp_model.CpModel()
    needs = [n for n in pi.needs if pi.remaining(n) > 0]
    zones = [z.id for z in scn.zones()]
    V = [v for v in scn.vehicles if pi.vehicle_free_at[v.id] < H]  # stranded vehicles are out
    K = range(slots)
    BIGT = 3 * H

    y, used, start, arrive, end, tt, has_cargo, has_teams = {}, {}, {}, {}, {}, {}, {}, {}
    for v in V:
        for k in K:
            reach = {z: pi.travel[(v.id, z)][0] for z in zones if pi.travel[(v.id, z)][0] is not None}
            for z in reach:
                y[v.id, k, z] = m.NewBoolVar(f"y_{v.id}_{k}_{z}")
            used[v.id, k] = m.NewBoolVar(f"used_{v.id}_{k}")
            m.Add(sum(y[v.id, k, z] for z in reach) == used[v.id, k])
            start[v.id, k] = m.NewIntVar(pi.vehicle_free_at[v.id], BIGT, f"start_{v.id}_{k}")
            tt[v.id, k] = sum(reach[z] * y[v.id, k, z] for z in reach)
            arrive[v.id, k] = m.NewIntVar(0, BIGT, f"arr_{v.id}_{k}")
            m.Add(arrive[v.id, k] == start[v.id, k] + tt[v.id, k])
            m.Add(arrive[v.id, k] <= H).OnlyEnforceIf(used[v.id, k])
            has_cargo[v.id, k] = m.NewBoolVar("")
            has_teams[v.id, k] = m.NewBoolVar("")
            m.AddImplication(has_cargo[v.id, k], used[v.id, k])
            m.AddImplication(has_teams[v.id, k], used[v.id, k])
            end[v.id, k] = m.NewIntVar(0, 2 * BIGT, f"end_{v.id}_{k}")
            m.Add(end[v.id, k] == arrive[v.id, k] + scn.unload_minutes * has_cargo[v.id, k]
                  + scn.team_drop_minutes * has_teams[v.id, k] + tt[v.id, k])
            if k > 0:
                m.Add(start[v.id, k] >= end[v.id, k - 1])
                m.AddImplication(used[v.id, k], used[v.id, k - 1])
            for h in scn.halts:  # the whole trip lies before or after each no-movement window
                if h.end <= pi.vehicle_free_at[v.id]:
                    continue
                before = m.NewBoolVar("")
                m.Add(end[v.id, k] <= h.start).OnlyEnforceIf([used[v.id, k], before])
                m.Add(start[v.id, k] >= h.end).OnlyEnforceIf([used[v.id, k], before.Not()])

    noncrit = {}  # reserved vehicle slot carries a non-critical load -> it must leave after `until`
    for v in V:
        if v.id in reserve:
            for k in K:
                b = noncrit[v.id, k] = m.NewBoolVar("")
                m.Add(start[v.id, k] >= reserve[v.id]).OnlyEnforceIf(b)

    objective = []
    on: dict = {}
    q: dict = {}
    x: dict = {}
    help_time = {}
    for n in needs:
        r = pi.remaining(n)
        w = URGENCY_WEIGHT[n.urgency]
        c_on, c_any = round(10000 * w / r), round(3000 * w / r)
        for v in V:
            for k in K:
                if (v.id, k, n.zone) not in y:
                    continue
                o = on[n.id, v.id, k] = m.NewBoolVar("")
                m.AddImplication(o, y[v.id, k, n.zone])
                m.Add(arrive[v.id, k] <= n.deadline).OnlyEnforceIf(o)
        if n.need_type in NEED_SUPPLY:
            terms_on, terms_any = [], []
            for v in V:
                for k in K:
                    if (v.id, k, n.zone) not in y:
                        continue
                    qq = q[n.id, v.id, k] = m.NewIntVar(0, r, "")
                    m.Add(qq <= r * y[v.id, k, n.zone])
                    if (v.id, k) in noncrit and n.urgency != "critical":
                        m.Add(qq <= r * noncrit[v.id, k])
                    m.Add(qq <= r * has_cargo[v.id, k])
                    qo = m.NewIntVar(0, r, "")
                    m.Add(qo <= qq)
                    m.Add(qo <= r * on[n.id, v.id, k])
                    terms_on.append(qo)
                    terms_any.append(qq)
            if terms_any:
                m.Add(sum(terms_any) <= r)
                objective += [c_on * t for t in terms_on] + [c_any * t for t in terms_any]
        else:
            skill = NEED_SKILL[n.need_type]
            qualified = [t for t in scn.teams if skill in t.skills and t.id not in pi.used_teams and t.available_from <= H]
            terms_on, terms_any = [], []
            ht = help_time[n.id] = m.NewIntVar(0, BIGT, "")
            for t in qualified:
                for v in V:
                    for k in K:
                        if (v.id, k, n.zone) not in y:
                            continue
                        xx = x[t.id, n.id, v.id, k] = m.NewBoolVar("")
                        m.AddImplication(xx, y[v.id, k, n.zone])
                        m.AddImplication(xx, has_teams[v.id, k])
                        if (v.id, k) in noncrit and n.urgency != "critical":
                            m.AddImplication(xx, noncrit[v.id, k])
                        m.Add(start[v.id, k] >= t.available_from).OnlyEnforceIf(xx)
                        m.Add(ht >= arrive[v.id, k]).OnlyEnforceIf(xx)
                        xo = m.NewBoolVar("")
                        m.AddImplication(xo, xx)
                        m.AddImplication(xo, on[n.id, v.id, k])
                        terms_on.append(xo)
                        terms_any.append(xx)
            if terms_any:
                m.Add(sum(terms_any) <= r)
                objective += [c_on * t for t in terms_on] + [c_any * t for t in terms_any]
            objective.append(-2 * w * ht)

    # a team is assigned at most once
    for t in scn.teams:
        xs = [val for (tid, *_), val in x.items() if tid == t.id]
        if xs:
            m.Add(sum(xs) <= 1)
    # per-trip capacity, seats, and cargo/team indicators
    supply_kg = {s.id: round(s.kg_per_unit * KG_SCALE) for s in scn.supplies}
    team_size = {t.id: t.size for t in scn.teams}
    for v in V:
        for k in K:
            loads = [(n, q[n.id, v.id, k]) for n in needs if (n.id, v.id, k) in q]
            m.Add(sum(supply_kg[NEED_SUPPLY[n.need_type]] * qq for n, qq in loads) <= round(v.capacity_kg * KG_SCALE))
            if loads:
                m.Add(sum(qq for _, qq in loads) >= 1).OnlyEnforceIf(has_cargo[v.id, k])
            else:
                m.Add(has_cargo[v.id, k] == 0)
            seats = [(tid, val) for (tid, _, vid, kk), val in x.items() if vid == v.id and kk == k]
            m.Add(sum(team_size[tid] * val for tid, val in seats) <= v.seats)
            if seats:
                m.Add(sum(val for _, val in seats) >= 1).OnlyEnforceIf(has_teams[v.id, k])
            else:
                m.Add(has_teams[v.id, k] == 0)
            m.Add(has_cargo[v.id, k] + has_teams[v.id, k] >= 1).OnlyEnforceIf(used[v.id, k])
            # prefer earlier arrivals, counting only trips that are actually used
            pen = m.NewIntVar(0, BIGT, "")
            m.Add(pen >= arrive[v.id, k] - BIGT * (1 - used[v.id, k]))
            objective.append(-1 * pen)
    # stock
    for s in scn.supplies:
        qs = [val for (nid, _, _), val in q.items() if NEED_SUPPLY[next(n for n in needs if n.id == nid).need_type] == s.id]
        if qs:
            m.Add(sum(qs) <= max(0, pi.stock_left.get(s.id, 0)))

    m.Maximize(sum(objective))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_seconds
    solver.parameters.num_workers = workers
    solver.parameters.random_seed = 0
    status = solver.Solve(m)
    status_name = solver.StatusName(status)
    trips: list[Trip] = list(pi.frozen)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for v in V:
            for k in K:
                if not solver.Value(used[v.id, k]):
                    continue
                z = next(zz for zz in zones if (v.id, k, zz) in y and solver.Value(y[v.id, k, zz]))
                allocs, cargo, team_ids = [], {}, []
                for n in needs:
                    if n.zone != z:
                        continue
                    if (n.id, v.id, k) in q and solver.Value(q[n.id, v.id, k]) > 0:
                        val = solver.Value(q[n.id, v.id, k])
                        sid = NEED_SUPPLY[n.need_type]
                        cargo[sid] = cargo.get(sid, 0) + val
                        allocs.append(Allocation(need_id=n.id, quantity=val))
                    tids = [tid for (tid, nid, vid, kk), val in x.items()
                            if nid == n.id and vid == v.id and kk == k and solver.Value(val)]
                    if tids:
                        team_ids += tids
                        allocs.append(Allocation(need_id=n.id, team_ids=tids, quantity=len(tids)))
                dep, arr, ret = solver.Value(start[v.id, k]), solver.Value(arrive[v.id, k]), solver.Value(end[v.id, k])
                trips.append(Trip(id=f"T-{v.id}-{pi.now}-{k + 1}", vehicle_id=v.id, zone=z, depart=dep, arrive=arr,
                                  return_at=ret, team_ids=team_ids, cargo=cargo, allocations=allocs,
                                  path=pi.travel[(v.id, z)][1]))
    trips.sort(key=lambda t: (t.depart, t.vehicle_id))
    policy = "mavryx_reserve" if reserve else "mavryx"
    p = Plan(id=f"P-{policy}-{scn.id}-{pi.now}", scenario_id=scn.id, policy=policy, planned_at=pi.now, trips=trips,
             solver_status=status_name, solve_ms=round((time.perf_counter() - t0) * 1000, 1),
             objective=solver.ObjectiveValue() if status in (cp_model.OPTIMAL, cp_model.FEASIBLE) else None)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        p.notes.append(f"CP-SAT returned {status_name}; no new trips planned")
    elif status == cp_model.FEASIBLE:
        p.notes.append(f"Time limit {max_seconds}s reached; best feasible plan returned (not proven optimal)")
    for vid, until in reserve.items():
        p.notes.append(f"{vid} held in reserve for critical requests until T+{until}")
    p.outcomes = evaluate(pi, trips)
    return p
