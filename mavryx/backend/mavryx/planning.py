"""The planning state both policies plan from, and planned-outcome evaluation.

A replan at minute `now` keeps every trip that has already departed (`frozen`): its cargo
is spent, its teams are committed, and its vehicle is busy until it returns. Only the
remaining quantities of each need are planned again.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import NEED_SKILL, NEED_SUPPLY, Need, NeedOutcome, Scenario, Trip
from .routing import travel_minutes


@dataclass
class PlanningInput:
    scenario: Scenario
    now: int
    closed: set[str]
    needs: list[Need]
    frozen: list[Trip] = field(default_factory=list)
    # derived
    covered: dict[str, int] = field(default_factory=dict)  # need -> units already on departed trips
    used_teams: set[str] = field(default_factory=set)
    stock_left: dict[str, int] = field(default_factory=dict)
    vehicle_free_at: dict[str, int] = field(default_factory=dict)
    travel: dict[tuple[str, str], tuple[int | None, list[str]]] = field(default_factory=dict)

    def remaining(self, need: Need) -> int:
        return max(0, need.quantity - self.covered.get(need.id, 0))


def build_input(scn: Scenario, now: int = 0, closed: set[str] | None = None, needs: list[Need] | None = None,
                frozen: list[Trip] | None = None, deployed_teams: set[str] | None = None) -> PlanningInput:
    # `closed` is the current authoritative state (closures and openings applied); None = state at T+0
    closed = set(closed) if closed is not None else scn.initially_closed()
    pi = PlanningInput(scenario=scn, now=now, closed=closed, needs=list(needs if needs is not None else scn.needs),
                       frozen=list(frozen or []))
    pi.stock_left = {s.id: s.stock for s in scn.supplies}
    pi.vehicle_free_at = {v.id: max(now, v.available_from) for v in scn.vehicles}
    pi.used_teams = set(deployed_teams or set())
    for t in pi.frozen:
        for sid, q in t.cargo.items():
            pi.stock_left[sid] = pi.stock_left.get(sid, 0) - q
        pi.used_teams.update(t.team_ids)
        pi.vehicle_free_at[t.vehicle_id] = max(pi.vehicle_free_at[t.vehicle_id], t.return_at)
        for a in t.allocations:
            pi.covered[a.need_id] = pi.covered.get(a.need_id, 0) + a.quantity
    for v in scn.vehicles:
        for z in scn.zones():
            pi.travel[(v.id, z.id)] = travel_minutes(scn, v, z.id, closed)
    return pi


def service_minutes(scn: Scenario, has_cargo: bool, has_teams: bool) -> int:
    return (scn.unload_minutes if has_cargo else 0) + (scn.team_drop_minutes if has_teams else 0)


def evaluate(pi: PlanningInput, trips: list[Trip]) -> list[NeedOutcome]:
    """Planned outcome of every need: covered on time, late, partial or unmet (with a reason)."""
    out = []
    for n in pi.needs:
        planned = on_time = 0
        first = None
        for t in trips:
            for a in t.allocations:
                if a.need_id != n.id or a.quantity <= 0:
                    continue
                planned += a.quantity
                if t.arrive <= n.deadline:
                    on_time += a.quantity
                first = t.arrive if first is None else min(first, t.arrive)
        if on_time >= n.quantity:
            status = "covered"
        elif planned >= n.quantity:
            status = "late"
        elif planned > 0:
            status = "partial"
        else:
            status = "unmet"
        out.append(NeedOutcome(
            need_id=n.id, zone=n.zone, need_type=n.need_type, urgency=n.urgency, requested=n.quantity,
            planned=planned, planned_on_time=on_time, first_arrival=first, deadline=n.deadline, status=status,
            reason="" if status == "covered" else shortfall_reason(pi, n, trips),
        ))
    return out


def shortfall_reason(pi: PlanningInput, n: Need, trips: list[Trip]) -> str:
    scn = pi.scenario
    reach = [v for v in scn.vehicles if pi.travel[(v.id, n.zone)][0] is not None]
    if not reach:
        return "No open route reaches this zone for any vehicle"
    if n.need_type in NEED_SKILL:
        skill = NEED_SKILL[n.need_type]
        qualified = [t for t in scn.teams if skill in t.skills]
        if not qualified:
            return f"No team has the {skill} skill"
        busy = {tid for tr in trips for tid in tr.team_ids} | pi.used_teams
        if all(t.id in busy for t in qualified):
            return f"All {skill}-qualified teams are already assigned"
    else:
        sid = NEED_SUPPLY[n.need_type]
        used = sum(tr.cargo.get(sid, 0) for tr in trips if not tr.frozen)
        if pi.stock_left.get(sid, 0) - used <= 0:
            return f"{scn.supply(sid).name} stock is exhausted"
    reach = [v for v in reach if pi.vehicle_free_at[v.id] < scn.horizon]
    if not reach:
        return "Every vehicle that could reach this zone is unavailable"
    fastest = min(pi.vehicle_free_at[v.id] + pi.travel[(v.id, n.zone)][0] for v in reach)
    if fastest > n.deadline:
        return f"Earliest possible arrival is T+{fastest} min, after the deadline T+{n.deadline}"
    return "Vehicle capacity or time was used for higher-priority needs"
