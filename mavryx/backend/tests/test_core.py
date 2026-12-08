"""Planner, baseline, checker and simulator."""

import pytest

from mavryx import baseline, planner
from mavryx.checker import check
from mavryx.models import Allocation, Trip
from mavryx.planning import build_input
from mavryx.scenario import HELDOUT_FAMILIES, base_drill, generate
from mavryx.simulator import simulate


@pytest.fixture
def scn():
    return base_drill()


def test_base_plan_is_feasible_and_covers_everything(scn):
    p = planner.plan(build_input(scn))
    assert p.solver_status == "OPTIMAL"
    assert check(scn, p).ok
    assert {o.need_id: o.status for o in p.outcomes} == {"N-A1": "covered", "N-A2": "covered", "N-B1": "covered",
                                                        "N-C1": "covered"}


def test_small_only_zone_is_served_by_small_vehicle(scn):
    p = planner.plan(build_input(scn))
    for t in p.trips:
        if t.zone == "C":
            assert t.vehicle_id == "JEEP-1"


def test_consolidation_beats_urgency_first_on_medical_arrival(scn):
    m = planner.plan(build_input(scn))
    b = baseline.plan(build_input(scn))
    arr = {o.need_id: o.first_arrival for o in m.outcomes}
    barr = {o.need_id: o.first_arrival for o in b.outcomes}
    assert arr["N-A2"] < barr["N-A2"]  # the medical team rides with the first wave instead of waiting
    assert check(scn, b).ok


def test_unmet_need_is_reported_with_reason(scn):
    scn.teams = [t for t in scn.teams if t.id != "M1"]  # no medical team at all
    p = planner.plan(build_input(scn))
    o = next(o for o in p.outcomes if o.need_id == "N-A2")
    assert o.status == "unmet" and "medical" in o.reason


def test_closed_route_forces_reroute(scn):
    pi = build_input(scn, closed={"E3", "E7"})
    p = planner.plan(pi)
    assert check(scn, p, closed={"E3", "E7"}).ok
    for t in p.trips:
        if t.zone == "B":
            assert "J2" in t.path


def test_unreachable_zone_is_unmet(scn):
    p = planner.plan(build_input(scn, closed={"E6"}))
    o = next(o for o in p.outcomes if o.need_id == "N-C1")
    assert o.status == "unmet" and "route" in o.reason.lower()


def test_replan_keeps_frozen_trips_and_teams(scn):
    first = planner.plan(build_input(scn))
    departed = [t.model_copy(update={"frozen": True}) for t in first.trips if t.depart < 30]
    pi = build_input(scn, now=30, frozen=departed)
    p = planner.plan(pi)
    assert check(scn, p).ok
    new = [t for t in p.trips if not t.frozen]
    used_before = {tid for t in departed for tid in t.team_ids}
    assert all(t.depart >= 30 for t in new)
    assert not used_before & {tid for t in new for tid in t.team_ids}


@pytest.mark.parametrize("family", HELDOUT_FAMILIES)
def test_generated_scenarios_plan_cleanly(family):
    for seed in (1000, 1001):
        scn = generate(family, seed)
        for pol in (planner.plan, baseline.plan):
            assert check(scn, pol(build_input(scn))).ok


def test_generator_is_deterministic():
    assert generate("holdout-late-surge", 1003) == generate("holdout-late-surge", 1003)


# ------------------------------------------------------------------ checker

def _trip(**kw):
    base = dict(id="X", vehicle_id="JEEP-1", zone="C", depart=0, arrive=55, return_at=125, path=["DEPOT", "J2", "C"],
                cargo={"water_litres": 100}, allocations=[Allocation(need_id="N-C1", quantity=100)])
    base.update(kw)
    return Trip(**base)


def _codes(scn, trips, **kw):
    from mavryx.models import Plan
    return {v.code for v in check(scn, Plan(id="p", scenario_id=scn.id, policy="officer_edit", trips=trips), **kw).violations}


def test_checker_accepts_valid_trip(scn):
    assert _codes(scn, [_trip()]) == set()


@pytest.mark.parametrize("change,code", [
    (dict(vehicle_id="TRUCK-1"), "ROUTE_VEHICLE_CLASS"),
    (dict(arrive=10), "TRAVEL_TOO_FAST"),
    (dict(cargo={"water_litres": 900}, allocations=[Allocation(need_id="N-C1", quantity=900)]), "CAPACITY_EXCEEDED"),
    (dict(cargo={"water_litres": 100}, allocations=[Allocation(need_id="N-C1", quantity=50)]), "CARGO_MISMATCH"),
    (dict(allocations=[Allocation(need_id="N-NOPE", quantity=100)]), "UNKNOWN_NEED"),
    (dict(zone="B", path=["DEPOT", "J2", "B"], arrive=50, return_at=115), "ZONE_MISMATCH"),
    (dict(path=["DEPOT", "C"]), "ROUTE_INVALID"),
])
def test_checker_rules(scn, change, code):
    assert code in _codes(scn, [_trip(**change)])


def test_checker_closed_road(scn):
    assert "ROUTE_CLOSED" in _codes(scn, [_trip()], closed={"E6"})


def test_checker_double_booking_and_skills(scn):
    a = _trip(id="a", zone="A", path=["DEPOT", "J1", "A"], arrive=35, return_at=75, cargo={}, team_ids=["R1"],
              allocations=[Allocation(need_id="N-A1", team_ids=["R1"], quantity=1)])
    b = a.model_copy(update={"id": "b", "depart": 10, "arrive": 45, "return_at": 85})
    codes = _codes(scn, [a, b])
    assert {"VEHICLE_DOUBLE_BOOKED", "TEAM_DOUBLE_BOOKED"} <= codes
    m = a.model_copy(update={"allocations": [Allocation(need_id="N-A2", team_ids=["R1"], quantity=1)]})
    assert "TEAM_UNQUALIFIED" in _codes(scn, [m])


def test_checker_stock_and_seats(scn):
    trips = [_trip(id=f"t{i}", vehicle_id="TRUCK-1", zone="B", path=["DEPOT", "J1", "B"], depart=i * 100,
                   arrive=i * 100 + 45, return_at=i * 100 + 105, cargo={"food_kits": 100},
                   allocations=[Allocation(need_id="N-B1", quantity=100)]) for i in range(2)]
    assert "STOCK_EXCEEDED" in _codes(scn, trips)
    crowded = _trip(zone="A", path=["DEPOT", "J1", "A"], arrive=35, return_at=75, cargo={}, team_ids=["R1", "R2"],
                    allocations=[Allocation(need_id="N-A1", team_ids=["R1", "R2"], quantity=2)])
    assert "SEATS_EXCEEDED" in _codes(scn, [crowded])


# ------------------------------------------------------------------ simulator

def test_simulation_is_reproducible(scn):
    a = simulate(scn, planner.plan, "m", seed=3).metrics
    b = simulate(scn, planner.plan, "m", seed=3).metrics
    a.pop("mean_replan_ms"), b.pop("mean_replan_ms")
    assert a == b


def test_simulation_applies_events_and_reports_unmet(scn):
    r = simulate(scn, planner.plan, "mavryx", seed=1)
    assert r.metrics["checker_violations"] == 0
    assert any(e["type"] == "event" and "E3" in e["detail"] for e in r.log)
    statuses = {p["need_id"]: p["status"] for p in r.metrics["per_need"]}
    assert statuses["N-B2"] == "unmet"  # the only medical team is already at Zone A


def test_vehicle_reroutes_when_road_closes_ahead():
    scn = base_drill()
    scn.events = [e for e in scn.events if e.kind == "close_route"]
    scn.events[0].at = 21  # close the bridge just as the first trips pass the junction
    plan = planner.plan(build_input(scn))
    plan.trips = [t for t in plan.trips if t.zone == "B"]
    for t in plan.trips:
        t.depart, t.arrive, t.return_at = 0, 45, 105
        t.path = ["DEPOT", "J1", "B"]
    assert plan.trips
    r = simulate(scn, None, "x", seed=0, initial=plan, replan_on_events=False, needs=scn.needs)
    assert any(e["type"] == "reroute" for e in r.log)
