"""Flood and cyclone rules: waterways, boats, no-movement windows, the reserve option."""

import dataclasses

from mavryx import baseline, planner
from mavryx.checker import check
from mavryx.config import load
from mavryx.planning import build_input
from mavryx.routing import travel_minutes
from mavryx.scenario import drill, generate
from mavryx.service import Service
from mavryx.simulator import World, simulate
from mavryx.store import Store


def _vclass(scn, vid):
    return next(v for v in scn.vehicles if v.id == vid).vclass


def test_water_level_drives_closures_and_waterways():
    scn = drill("flood")
    assert {"E4", "E5"} <= scn.initially_closed()  # river already above these roads at T+0
    assert "W4" not in scn.initially_closed()  # ... so the flooded river road is navigable by boat
    kinds = {(e.at, e.kind, e.edge_id) for e in scn.events if e.edge_id}
    assert (75, "close_route", "E2") in kinds and (75, "open_route", "W2") in kinds


def test_boats_only_on_water_and_road_vehicles_only_on_roads():
    scn = drill("flood")
    boat = next(v for v in scn.vehicles if v.vclass == "boat")
    truck = next(v for v in scn.vehicles if v.vclass == "large")
    assert travel_minutes(scn, truck, "C")[0] is None  # village only reachable by boat at T+0
    assert travel_minutes(scn, boat, "C")[0] is not None
    assert travel_minutes(scn, boat, "B")[1] == ["DEPOT", "C", "B"]  # only via the flooded village link
    p = planner.plan(build_input(scn))
    assert check(scn, p).ok
    for t in p.trips:
        if t.zone == "C":
            assert _vclass(scn, t.vehicle_id) == "boat"
    # hand a boat trip to the truck: the checker must refuse it
    bt = next(t for t in p.trips if _vclass(scn, t.vehicle_id) == "boat")
    bad = p.model_copy(deep=True)
    tb = next(t for t in bad.trips if t.id == bt.id)
    tb.vehicle_id, tb.depart, tb.arrive, tb.return_at = truck.id, tb.depart + 3000, tb.arrive + 3000, tb.return_at + 3000
    # the parallel road is under water (closed), and there is no other road: refused either way
    assert {"ROUTE_CLOSED", "ROUTE_VEHICLE_CLASS"} & {v.code for v in check(scn, bad).violations}


def test_closed_set_is_authoritative():
    scn = drill("flood")
    boat = next(v for v in scn.vehicles if v.vclass == "boat")
    # W2 is closed at T+0 (street not flooded yet); passing the later state opens it
    assert "W2" in build_input(scn).closed
    pi = build_input(scn, now=80, closed=(scn.initially_closed() - {"W2"}) | {"E2"})
    assert pi.travel[(boat.id, "A")][1] == ["DEPOT", "J1", "A"]


def test_cyclone_halt_respected_by_both_policies_and_checked():
    scn = drill("cyclone")
    h = scn.halts[0]
    for p in (planner.plan(build_input(scn)), baseline.plan(build_input(scn))):
        assert check(scn, p).ok, [v.message for v in check(scn, p).violations]
        for t in p.trips:
            assert t.return_at <= h.start or t.depart >= h.end, (p.policy, t)
    p = planner.plan(build_input(scn))
    bad = p.model_copy(deep=True)
    t = bad.trips[0]
    shift = h.start + 1 - t.depart
    t.depart, t.arrive, t.return_at = t.depart + shift, t.arrive + shift, t.return_at + shift
    assert "HALT_WINDOW" in {v.code for v in check(scn, bad).violations}


def test_simulator_shelters_vehicles_caught_by_a_halt():
    """Travel-time noise can push a vehicle that is already out into the window: it waits it out."""
    scn = drill("cyclone")
    h = scn.halts[0]
    world = World(scn, seed=1, noise_sigma=0.0)
    truck = next(v for v in scn.vehicles if v.vclass == "large")
    log: list = []
    t, ok, node = world.drive(truck, "DEPOT", "A", h.start - 5, log, "T-test")  # E1 takes 20 min: inside the window
    assert ok and node == "A"
    shelter = [x for x in log if x["type"] == "shelter"]
    assert len(shelter) == 1 and shelter[0]["t"] == h.start + 15
    # waits at the junction until the window ends; the coast road closes at landfall's end, so it reroutes via B
    assert t == h.end + 25 + 18 and any(x["type"] == "reroute" for x in log)


def test_reserve_holds_vehicle_for_critical_requests():
    scn = drill("flood")
    p = planner.plan(build_input(scn), reserve={"BOAT-2": 240})
    assert p.policy == "mavryx_reserve" and check(scn, p).ok
    crit = {n.id for n in scn.needs if n.urgency == "critical"}
    for t in p.trips:
        if t.vehicle_id == "BOAT-2" and t.depart < 240:
            assert {a.need_id for a in t.allocations} <= crit


def test_hazard_families_are_valid_and_deterministic():
    for fam in ("dev-flood", "holdout-flood-surge", "dev-cyclone", "holdout-cyclone-landfall"):
        a, b = generate(fam, 3), generate(fam, 3)
        assert a.model_dump() == b.model_dump()
        r = simulate(a, lambda pi: planner.plan(pi), "mavryx", seed=3)
        assert r.metrics["checker_violations"] == 0


def test_service_flood_drill_with_reserve(tmp_path):
    svc = Service(dataclasses.replace(load(), agnes_api_key="", db_path=str(tmp_path / "t.db")),
                  store=Store(str(tmp_path / "t.db")))
    d = svc.create_drill("flood")
    assert d["hazard"] == "flood" and {"E4", "E5"} <= set(d["closed"])
    out = svc.generate_plans(d["id"], reserve_vehicle="BOAT-2", reserve_until=240)
    assert out["mavryx"]["plan"]["policy"] == "mavryx_reserve" and out["mavryx"]["check"]["ok"]
    svc.advance(d["id"], 80)
    d2 = svc.drill(d["id"])
    assert "E2" in d2["closed"] and "W2" not in d2["closed"]


def test_study_export_reads_decision_log(tmp_path):
    from mavryx.study import rows
    store = Store(str(tmp_path / "s.db"))
    svc = Service(dataclasses.replace(load(), agnes_api_key="", db_path=str(tmp_path / "s.db")), store=store)
    d = svc.create_drill("cyclone", preconfirmed="all")
    out = svc.generate_plans(d["id"])
    svc.decide_plan(out["mavryx"]["id"], "approve")
    svc.simulate(d["id"])
    r = rows(store)[0]
    assert r["hazard"] == "cyclone" and r["plan_approved"] == 1 and r["s_to_first_approval"] is not None
    assert r["replay_on_time"] is not None
