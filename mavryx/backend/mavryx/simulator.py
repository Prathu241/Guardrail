"""Seeded replay simulator, written separately from the planner.

The simulator is "the world". It executes a policy's trips edge by edge with travel-time
noise, applies the scenario's events at their fixed times (road closures, new requests),
reroutes vehicles whose road closes in front of them, and lets the policy replan at every
event. Trips that have already departed are frozen for the replan.

Both policies see the same scenario, the same events and the same travel-time noise
(common random numbers: noise depends on seed, road and hour, not on the policy), so their
results are paired.
"""

from __future__ import annotations

import heapq
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .checker import check
from .models import Need, Plan, Scenario, Trip
from .planning import PlanningInput, build_input

Policy = Callable[[PlanningInput], Plan]


@dataclass
class Delivery:
    need_id: str
    quantity: int
    at: int
    trip_id: str


@dataclass
class SimResult:
    scenario_id: str
    policy: str
    seed: int
    deliveries: list[Delivery] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)
    plans: list[Plan] = field(default_factory=list)
    replan_ms: list[float] = field(default_factory=list)
    check_violations: int = 0
    blocked_trips: int = 0
    needs: list[Need] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


class World:
    def __init__(self, scn: Scenario, seed: int, noise_sigma: float = 0.15):
        self.scn = scn
        self.seed = seed
        self.sigma = noise_sigma
        self.closures = sorted((e.at, e.edge_id) for e in scn.events if e.kind == "close_route")
        self.openings = sorted((e.at, e.edge_id) for e in scn.events if e.kind == "open_route")
        self.adj: dict[str, list[tuple[str, object]]] = {}
        for e in scn.edges:
            self.adj.setdefault(e.a, []).append((e.b, e))
            self.adj.setdefault(e.b, []).append((e.a, e))

    def closed_at(self, t: float) -> set[str]:
        closed = {e.id for e in self.scn.edges if not e.open}
        events = sorted([(a, eid, "c") for a, eid in self.closures] + [(a, eid, "o") for a, eid in self.openings])
        for at, eid, kind in events:
            if at <= t:
                (closed.add if kind == "c" else closed.discard)(eid)
        return closed

    @staticmethod
    def _class_ok(e, vclass: str) -> bool:
        if e.mode == "water":
            return vclass == "boat"
        if vclass == "boat":
            return False
        return not (e.max_class == "small" and vclass != "small")

    def shelter(self, t: float, log: list, trip_id: str, vehicle_id: str) -> float:
        """Cyclone rule: a vehicle that would move inside a no-movement window waits it out."""
        for h in self.scn.halts:
            if h.start <= t < h.end:
                log.append({"t": round(t), "type": "shelter", "trip": trip_id, "vehicle": vehicle_id,
                            "detail": f"No movement until T+{h.end}" + (f" ({h.reason})" if h.reason else "")})
                return float(h.end)
        return t

    def noise(self, edge_id: str, t: float) -> float:
        h = 2166136261
        for ch in f"{self.seed}|{edge_id}|{int(t // 60)}".encode():
            h = ((h ^ ch) * 16777619) % (2**32)
        return float(np.exp(np.random.default_rng(h).normal(0.0, self.sigma)))

    def _route(self, src: str, dst: str, vclass: str, t: float) -> list[str] | None:
        closed = self.closed_at(t)
        dist, prev, pq = {src: 0.0}, {}, [(0.0, src)]
        while pq:
            d, u = heapq.heappop(pq)
            if u == dst:
                break
            if d > dist[u]:
                continue
            for v, e in self.adj.get(u, []):
                if e.id in closed or not self._class_ok(e, vclass):
                    continue
                if d + e.minutes < dist.get(v, math.inf):
                    dist[v], prev[v] = d + e.minutes, u
                    heapq.heappush(pq, (d + e.minutes, v))
        if dst not in dist:
            return None
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        return path[::-1]

    def drive(self, vehicle, src: str, dst: str, t: float, log: list, trip_id: str) -> tuple[float, bool, str]:
        """Drive edge by edge, re-routing at each node. Returns (time, reached, node where it stopped)."""
        node = src
        planned = self._route(src, dst, vehicle.vclass, t) or []
        while node != dst:
            t = self.shelter(t, log, trip_id, vehicle.id)
            path = self._route(node, dst, vehicle.vclass, t)
            if path is None:
                log.append({"t": round(t), "type": "blocked", "trip": trip_id, "vehicle": vehicle.id, "at": node,
                            "detail": f"No open road from {node} to {dst}"})
                return t, False, node
            if node in planned and path != planned[planned.index(node):]:
                log.append({"t": round(t), "type": "reroute", "trip": trip_id, "vehicle": vehicle.id, "at": node,
                            "detail": "Road closed ahead; new route " + " -> ".join(path)})
            planned = path
            nxt = path[1]
            e = next(e for v, e in self.adj[node] if v == nxt and e.id not in self.closed_at(t)
                     and self._class_ok(e, vehicle.vclass))
            t += e.minutes * vehicle.speed_factor * self.noise(e.id, t)
            node = nxt
        return t, True, node


def simulate(scn: Scenario, policy: Policy | None, policy_name: str, seed: int = 0, noise_sigma: float = 0.15,
             initial: Plan | None = None, replan_on_events: bool = True, needs: list[Need] | None = None) -> SimResult:
    """Closed loop (policy replans at each event) or, with `initial` and replan_on_events=False,
    a static replay of one saved plan under the scenario's events."""
    world = World(scn, seed, noise_sigma)
    res = SimResult(scenario_id=scn.id, policy=policy_name, seed=seed)
    vehicles = {v.id: v for v in scn.vehicles}
    known: list[Need] = list(needs if needs is not None else scn.needs)
    ready_at = {v.id: float(v.available_from) for v in scn.vehicles}
    team_free = {t.id: float(t.available_from) for t in scn.teams}
    stock = {s.id: s.stock for s in scn.supplies}
    pending: dict[str, list[Trip]] = {v.id: [] for v in scn.vehicles}
    departed: list[Trip] = []
    failed_before: dict[str, float] = {}  # trip id -> time the failure became known
    observed: dict[str, tuple[float, float, float]] = {}  # trip id -> actual (depart, arrive, back)

    def replan(now: int):
        closed = world.closed_at(now)
        frozen = []
        for t in departed:
            ft = t.model_copy(deep=True)
            dep, arr, back = observed[t.id]
            ft.depart, ft.arrive = math.ceil(dep), math.ceil(arr)
            ft.return_at = max(ft.arrive, math.ceil(back)) if back != math.inf else 10**6
            if t.id in failed_before and failed_before[t.id] <= now:
                ft.allocations, ft.team_ids, ft.cargo = [], [], {}
            ft.frozen = True
            frozen.append(ft)
        pi = build_input(scn, now=now, closed=closed, needs=known, frozen=frozen)
        for vid in ready_at:  # the vehicle reports when it will be back
            pi.vehicle_free_at[vid] = 10**6 if ready_at[vid] == math.inf else max(now, math.ceil(ready_at[vid]))
        t0 = time.perf_counter()
        if now == 0 and initial is not None:
            p = initial.model_copy(deep=True)
            for t in p.trips:
                t.frozen = False
            p.planned_at = 0
        else:
            p = policy(pi)
        res.replan_ms.append(round((time.perf_counter() - t0) * 1000, 2))
        cr = check(scn, p, needs=known, closed=closed)
        res.check_violations += len(cr.violations)
        res.plans.append(p)
        res.log.append({"t": now, "type": "plan", "detail": f"{policy_name} planned {sum(not t.frozen for t in p.trips)} "
                        f"trips ({p.solver_status}, {res.replan_ms[-1]} ms)", "violations": len(cr.violations)})
        plan_level = [v for v in cr.violations if v.trip_id is None]
        if plan_level:  # the checker blocks the whole plan: nothing new is dispatched from it
            res.log.append({"t": now, "type": "plan_blocked", "detail": "; ".join(v.message for v in plan_level)})
        for vid in pending:
            pending[vid] = [] if plan_level else sorted(
                [t for t in p.trips if not t.frozen and t.vehicle_id == vid and not _trip_bad(cr, t)],
                key=lambda t: t.depart)

    def execute(trip: Trip):
        v = vehicles[trip.vehicle_id]
        dep = max([trip.depart, ready_at[v.id]] + [team_free[t] for t in trip.team_ids])
        # stock is drawn at departure; if the world has less than planned, carry what exists
        cargo = {sid: min(q, stock.get(sid, 0)) for sid, q in trip.cargo.items()}
        for sid, q in cargo.items():
            stock[sid] -= q
        res.log.append({"t": round(dep), "type": "depart", "trip": trip.id, "vehicle": v.id, "zone": trip.zone,
                        "teams": trip.team_ids, "cargo": cargo})
        arr, ok, stop = world.drive(v, scn.depot, trip.zone, dep, res.log, trip.id)
        departed.append(trip)
        for tid in trip.team_ids:
            team_free[tid] = math.inf
        if ok:
            left = dict(cargo)
            for a in trip.allocations:
                n = next((n for n in known if n.id == a.need_id), None)
                qty = a.quantity
                if n is not None and n.need_type in ("food", "water"):
                    sid = "food_kits" if n.need_type == "food" else "water_litres"
                    qty = min(qty, left.get(sid, 0))
                    left[sid] = left.get(sid, 0) - qty
                if qty > 0:
                    res.deliveries.append(Delivery(need_id=a.need_id, quantity=qty, at=round(arr), trip_id=trip.id))
            res.log.append({"t": round(arr), "type": "arrive", "trip": trip.id, "vehicle": v.id, "zone": trip.zone})
            service = (scn.unload_minutes if cargo else 0) + (scn.team_drop_minutes if trip.team_ids else 0)
            back, ok_back, _ = world.drive(v, trip.zone, scn.depot, arr + service, res.log, trip.id)
        else:
            res.blocked_trips += 1
            failed_before[trip.id] = arr
            for sid, q in cargo.items():
                stock[sid] += q
            back, ok_back, _ = world.drive(v, stop, scn.depot, arr, res.log, trip.id)
            for tid in trip.team_ids:  # teams come back with the vehicle and can be reassigned
                team_free[tid] = back if ok_back else math.inf
        ready_at[v.id] = back if ok_back else math.inf
        observed[trip.id] = (dep, arr, ready_at[v.id])
        if ok_back:
            res.log.append({"t": round(ready_at[v.id]), "type": "return", "trip": trip.id, "vehicle": v.id})
        else:
            res.log.append({"t": round(arr), "type": "stranded", "trip": trip.id, "vehicle": v.id,
                            "detail": "Vehicle cannot get back to the depot on open roads"})

    def run_until(t_end: float):
        while True:
            best = None
            for vid, q in pending.items():
                if q:
                    dep = max(q[0].depart, ready_at[vid])
                    if dep < t_end and (best is None or dep < best[0]):
                        best = (dep, vid)
            if best is None:
                return
            execute(pending[best[1]].pop(0))

    replan(0)
    for ev in sorted(scn.events, key=lambda e: e.at):
        run_until(ev.at)
        if ev.kind == "new_need" and ev.need:
            known.append(ev.need)
            res.log.append({"t": ev.at, "type": "event", "detail": f"New request {ev.need.id}: {ev.need.quantity} "
                            f"{ev.need.unit} of {ev.need.need_type} in zone {ev.need.zone} ({ev.need.urgency})"})
        else:
            res.log.append({"t": ev.at, "type": "event", "detail": f"Route {ev.edge_id} {'closed' if ev.kind == 'close_route' else 'opened'}"
                            + (f": {ev.note}" if ev.note else "")})
        if replan_on_events and policy is not None:
            replan(ev.at)
    run_until(math.inf)
    res.needs = known
    res.log.sort(key=lambda r: (r["t"] if r["t"] is not None else 10**9))
    res.metrics = metrics(scn, res)
    return res


def _trip_bad(cr, trip: Trip) -> bool:
    return any(v.trip_id == trip.id for v in cr.violations)


def metrics(scn: Scenario, res: SimResult) -> dict:
    H = scn.horizon
    per_need = []
    for n in res.needs:
        ds = [d for d in res.deliveries if d.need_id == n.id]
        got = sum(d.quantity for d in ds)
        on_time = sum(d.quantity for d in ds if d.at <= n.deadline)
        first = min((d.at for d in ds), default=None)
        per_need.append({
            "need_id": n.id, "zone": n.zone, "need_type": n.need_type, "urgency": n.urgency,
            "requested": n.quantity, "delivered": got, "on_time": on_time, "first_arrival": first,
            "deadline": n.deadline, "created_at": n.created_at,
            "status": "covered" if on_time >= n.quantity else "late" if got >= n.quantity else
            "partial" if got > 0 else "unmet",
        })
    critical = [p for p in per_need if p["urgency"] == "critical"]
    wait = [((p["first_arrival"] if p["first_arrival"] is not None else H) - p["created_at"]) for p in critical]
    supply = [p for p in per_need if p["need_type"] in ("food", "water")]
    return {
        "needs": len(per_need),
        "fulfilled_on_time": sum(p["status"] == "covered" for p in per_need),
        "fulfilled_on_time_rate": round(sum(p["status"] == "covered" for p in per_need) / max(1, len(per_need)), 4),
        "unserved_requests": sum(p["status"] == "unmet" for p in per_need),
        "unmet_food_kits": sum(p["requested"] - min(p["delivered"], p["requested"]) for p in supply if p["need_type"] == "food"),
        "unmet_water_litres": sum(p["requested"] - min(p["delivered"], p["requested"]) for p in supply if p["need_type"] == "water"),
        "critical_needs": len(critical),
        "mean_wait_critical_min": round(float(np.mean(wait)), 2) if wait else None,
        "max_wait_critical_min": round(float(np.max(wait)), 2) if wait else None,
        "critical_unserved": sum(p["first_arrival"] is None for p in critical),
        "blocked_trips": res.blocked_trips,
        "checker_violations": res.check_violations,
        "replans": len(res.replan_ms),
        "mean_replan_ms": round(float(np.mean(res.replan_ms[1:])), 2) if len(res.replan_ms) > 1 else None,
        "per_need": per_need,
    }
