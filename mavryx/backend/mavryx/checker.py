"""Deterministic plan checker.

Written separately from the planner: it does not call the solver or the shortest-path code.
It re-derives every rule from the scenario and the plan's own trips, so it also catches
mistakes in officer edits and in the planner itself. A plan with any violation cannot be
approved.
"""

from __future__ import annotations

import math
from collections import defaultdict

from .models import NEED_SKILL, NEED_SUPPLY, CheckResult, Plan, Scenario, Violation


def check(scn: Scenario, plan: Plan, needs=None, closed: set[str] | None = None,
          deployed_teams: set[str] | None = None) -> CheckResult:
    closed = set(closed) if closed is not None else scn.initially_closed()
    needs = {n.id: n for n in (needs if needs is not None else scn.needs)}
    vehicles = {v.id: v for v in scn.vehicles}
    teams = {t.id: t for t in scn.teams}
    zones = {p.id for p in scn.places if p.kind == "zone"}
    edge_at = {}
    for e in scn.edges:
        edge_at.setdefault((e.a, e.b), []).append(e)
        if e.a != e.b:
            edge_at.setdefault((e.b, e.a), []).append(e)
    v_out: list[Violation] = []
    warn: list[str] = []

    def bad(code: str, msg: str, trip=None):
        v_out.append(Violation(code=code, message=msg, trip_id=trip.id if trip else None))

    team_uses: dict[str, list[str]] = defaultdict(list)
    stock_used: dict[str, int] = defaultdict(int)
    delivered: dict[str, int] = defaultdict(int)
    by_vehicle = defaultdict(list)

    for t in plan.trips:
        v = vehicles.get(t.vehicle_id)
        if v is None:
            bad("UNKNOWN_VEHICLE", f"Vehicle {t.vehicle_id} does not exist", t)
            continue
        by_vehicle[v.id].append(t)
        if t.zone not in zones:
            bad("UNKNOWN_ZONE", f"Zone {t.zone} does not exist", t)
            continue
        if not (t.depart <= t.arrive <= t.return_at):
            bad("TIME_ORDER", f"Times out of order: depart {t.depart}, arrive {t.arrive}, return {t.return_at}", t)
        if not t.frozen and t.depart < plan.planned_at:
            bad("DEPARTS_IN_PAST", f"Departs at T+{t.depart}, before the plan time T+{plan.planned_at}", t)
        if t.depart < v.available_from:
            bad("VEHICLE_UNAVAILABLE", f"{v.name} is not available until T+{v.available_from}", t)

        # route: a connected chain of edges from depot to zone that this vehicle may use
        if not t.path or t.path[0] != scn.depot or t.path[-1] != t.zone:
            bad("ROUTE_INVALID", f"Route must run from {scn.depot} to {t.zone}", t)
        else:
            minutes = 0.0
            for a, b in zip(t.path, t.path[1:], strict=False):
                # a road and a waterway can join the same two places: take the one this vehicle uses
                cands = edge_at.get((a, b), [])
                mode = "water" if v.vclass == "boat" else "road"
                e = min(cands, key=lambda c: (c.mode != mode, c.id in closed, c.minutes)) if cands else None
                if e is None:
                    bad("ROUTE_INVALID", f"No road between {a} and {b}", t)
                    break
                if not t.frozen and (e.id in closed):
                    bad("ROUTE_CLOSED", f"Road {e.name or e.id} ({a}-{b}) is closed", t)
                if e.mode == "water" and v.vclass != "boat":
                    bad("ROUTE_VEHICLE_CLASS", f"{e.name or e.id} is a waterway; {v.name} is not a boat", t)
                elif e.mode == "road" and v.vclass == "boat":
                    bad("ROUTE_VEHICLE_CLASS", f"{e.name or e.id} is a road; {v.name} is a boat", t)
                elif e.mode == "road" and e.max_class == "small" and v.vclass != "small":
                    bad("ROUTE_VEHICLE_CLASS", f"{e.name or e.id} only allows small vehicles; {v.name} is {v.vclass}", t)
                minutes += e.minutes
            else:
                if t.frozen:  # already departed: observed times, not a plan
                    need_min = 0
                else:
                    need_min = math.ceil(minutes * v.speed_factor)
                if need_min and t.arrive - t.depart < need_min:
                    bad("TRAVEL_TOO_FAST", f"Arrives {t.arrive - t.depart} min after departure; the route takes {need_min} min", t)
                if need_min and t.return_at - t.arrive < need_min:
                    bad("RETURN_TOO_FAST", f"Returns {t.return_at - t.arrive} min after arrival; the route takes {need_min} min", t)

        # people
        seats = 0
        for tid in t.team_ids:
            tm = teams.get(tid)
            if tm is None:
                bad("UNKNOWN_TEAM", f"Team {tid} does not exist", t)
                continue
            team_uses[tid].append(t.id)
            seats += tm.size
            if t.depart < tm.available_from:
                bad("TEAM_UNAVAILABLE", f"{tm.name} is not available until T+{tm.available_from}", t)
        if seats > v.seats:
            bad("SEATS_EXCEEDED", f"{seats} people on board; {v.name} has {v.seats} seats", t)

        # cargo
        kg = 0.0
        for sid, qty in t.cargo.items():
            try:
                item = scn.supply(sid)
            except StopIteration:
                bad("UNKNOWN_SUPPLY", f"Supply {sid} does not exist", t)
                continue
            if qty < 0:
                bad("NEGATIVE_CARGO", f"Negative quantity of {item.name}", t)
            kg += qty * item.kg_per_unit
            stock_used[sid] += qty
        if kg > v.capacity_kg + 1e-6:
            bad("CAPACITY_EXCEEDED", f"Load {kg:.0f} kg exceeds {v.name} capacity {v.capacity_kg:.0f} kg", t)

        # allocations must match what is on board
        alloc_cargo: dict[str, int] = defaultdict(int)
        alloc_teams: list[str] = []
        for a in t.allocations:
            n = needs.get(a.need_id)
            if n is None:
                bad("UNKNOWN_NEED", f"Need {a.need_id} is not a confirmed need", t)
                continue
            if n.zone != t.zone:
                bad("ZONE_MISMATCH", f"Need {n.id} is in zone {n.zone}; the trip goes to {t.zone}", t)
            if n.need_type in NEED_SKILL:
                skill = NEED_SKILL[n.need_type]
                if a.quantity != len(a.team_ids):
                    bad("ALLOCATION_MISMATCH", f"Need {n.id}: quantity {a.quantity} but {len(a.team_ids)} teams", t)
                for tid in a.team_ids:
                    tm = teams.get(tid)
                    if tm and skill not in tm.skills:
                        bad("TEAM_UNQUALIFIED", f"{tm.name} lacks the {skill} skill required by {n.id}", t)
                    if tid not in t.team_ids:
                        bad("TEAM_NOT_ON_TRIP", f"{tid} is allocated to {n.id} but not on the vehicle", t)
                alloc_teams += a.team_ids
            else:
                if a.team_ids:
                    bad("ALLOCATION_MISMATCH", f"Supply need {n.id} cannot take teams", t)
                alloc_cargo[NEED_SUPPLY[n.need_type]] += a.quantity
            delivered[n.id] += a.quantity
        for sid in set(alloc_cargo) | set(t.cargo):
            if alloc_cargo.get(sid, 0) != t.cargo.get(sid, 0):
                bad("CARGO_MISMATCH", f"{sid}: {t.cargo.get(sid, 0)} on board but {alloc_cargo.get(sid, 0)} allocated", t)
        for tid in t.team_ids:
            if tid not in alloc_teams:
                bad("TEAM_UNALLOCATED", f"{tid} is on board without an assigned need", t)
        for h in scn.halts:
            if not t.frozen and t.depart < h.end and t.return_at > h.start:
                bad("HALT_WINDOW", f"Vehicle on the move during the no-movement window T+{h.start}-T+{h.end}"
                    + (f" ({h.reason})" if h.reason else ""), t)
        if t.arrive > scn.horizon:
            warn.append(f"Trip {t.id} arrives after the drill horizon (T+{scn.horizon})")

    for vid, ts in by_vehicle.items():
        ts.sort(key=lambda x: x.depart)
        for a, b in zip(ts, ts[1:], strict=False):
            if b.depart < a.return_at:
                bad("VEHICLE_DOUBLE_BOOKED",
                    f"{vehicles[vid].name} leaves on {b.id} at T+{b.depart} before returning from {a.id} at T+{a.return_at}", b)
    for tid, trips in team_uses.items():
        if len(trips) > 1:
            bad("TEAM_DOUBLE_BOOKED", f"{teams[tid].name} is on {len(trips)} trips: {', '.join(trips)}")
    for tid in set(team_uses) & set(deployed_teams or set()):
        bad("TEAM_DOUBLE_BOOKED", f"{teams[tid].name} is already deployed")
    for sid, qty in stock_used.items():
        item = scn.supply(sid)
        if qty > item.stock:
            bad("STOCK_EXCEEDED", f"Plan uses {qty} {item.unit} of {item.name}; stock is {item.stock}")
    for nid, qty in delivered.items():
        if nid in needs and qty > needs[nid].quantity:
            warn.append(f"Need {nid} receives {qty}, more than the {needs[nid].quantity} requested")
    return CheckResult(ok=not v_out, violations=v_out, warnings=warn)
