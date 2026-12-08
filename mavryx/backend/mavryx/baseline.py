"""Urgency-first baseline: the comparison workflow.

Needs are served one at a time in order of urgency, then deadline. Each need gets the
vehicle that can reach it soonest, loaded with as much as fits; one need per trip. It obeys
the same rules as MAVRYX (skills, stock, capacity, seats, open routes), so both plans are
feasible and the comparison is about coordination, not rule-breaking.
"""

from __future__ import annotations

import time

from .models import NEED_SKILL, NEED_SUPPLY, URGENCY_RANK, Allocation, Plan, Trip
from .planning import PlanningInput, evaluate, service_minutes


def clear_of_halts(scn, dep: int, length: int) -> int:
    """Shift a departure until the whole round trip avoids every no-movement window."""
    moved = True
    while moved:
        moved = False
        for h in scn.halts:
            if dep < h.end and dep + length > h.start:
                dep, moved = h.end, True
    return dep


def plan(pi: PlanningInput) -> Plan:
    t0 = time.perf_counter()
    scn = pi.scenario
    free = dict(pi.vehicle_free_at)
    stock = dict(pi.stock_left)
    used_teams = set(pi.used_teams)
    trips: list[Trip] = list(pi.frozen)
    order = sorted((n for n in pi.needs if pi.remaining(n) > 0),
                   key=lambda n: (URGENCY_RANK[n.urgency], n.deadline, n.created_at, n.id))
    counter = 0
    for n in order:
        remaining = pi.remaining(n)
        for _ in range(20):  # bounded number of trips per need
            if remaining <= 0:
                break
            options = []
            svc = service_minutes(scn, n.need_type in NEED_SUPPLY, n.need_type in NEED_SKILL)
            for v in scn.vehicles:
                tt = pi.travel[(v.id, n.zone)][0]
                if tt is None:
                    continue
                arr = clear_of_halts(scn, free[v.id], 2 * tt + svc) + tt
                if arr > scn.horizon:
                    continue
                options.append((arr, v.id, v, tt))
            if n.need_type in NEED_SKILL:
                skill = NEED_SKILL[n.need_type]
                pool = [t for t in scn.teams if skill in t.skills and t.id not in used_teams]
                options = [o for o in options if pool and o[2].seats >= min(t.size for t in pool)]
                if not pool or not options:
                    break
                arr, _, v, tt = min(options)
                seats, team_ids = v.seats, []
                for t in sorted(pool, key=lambda t: (t.available_from, t.id)):
                    if len(team_ids) < remaining and t.size <= seats:
                        team_ids.append(t.id)
                        seats -= t.size
                avail = {t.id: t.available_from for t in scn.teams}
                dep = max([free[v.id]] + [avail[tid] for tid in team_ids])
                cargo, allocs = {}, [Allocation(need_id=n.id, team_ids=team_ids, quantity=len(team_ids))]
                used_teams.update(team_ids)
                remaining -= len(team_ids)
            else:
                sid = NEED_SUPPLY[n.need_type]
                if stock.get(sid, 0) <= 0 or not options:
                    break
                arr, _, v, tt = min(options)
                fit = int(v.capacity_kg // scn.supply(sid).kg_per_unit)
                qty = min(remaining, stock[sid], fit)
                if qty <= 0:
                    break
                stock[sid] -= qty
                remaining -= qty
                dep, team_ids = free[v.id], []
                cargo, allocs = {sid: qty}, [Allocation(need_id=n.id, quantity=qty)]
            counter += 1
            ret_len = 2 * tt + service_minutes(scn, bool(cargo), bool(team_ids))
            dep = clear_of_halts(scn, dep, ret_len)
            arrive = dep + tt
            ret = dep + ret_len
            free[v.id] = ret
            trips.append(Trip(id=f"B-{v.id}-{pi.now}-{counter}", vehicle_id=v.id, zone=n.zone, depart=dep,
                              arrive=arrive, return_at=ret, team_ids=team_ids, cargo=cargo, allocations=allocs,
                              path=pi.travel[(v.id, n.zone)][1]))
    trips.sort(key=lambda t: (t.depart, t.vehicle_id))
    p = Plan(id=f"P-urgency-{scn.id}-{pi.now}", scenario_id=scn.id, policy="urgency_first", planned_at=pi.now,
             trips=trips, solver_status="HEURISTIC", solve_ms=round((time.perf_counter() - t0) * 1000, 2))
    p.outcomes = evaluate(pi, trips)
    return p
