"""Hazard-specific drills: flood and cyclone.

Flood: roads have an elevation. When the river level (a timeline in the scenario) rises above
it, the road closes and the flooded street becomes a waterway that only boats can use
(`floods_to`). The depot's boat launch channel is always open. Surges of critical rescue
requests arrive after low areas are cut off by road, which is when holding a boat in reserve
can pay off (see the `mavryx_reserve` policy and the benchmark ablation).

Cyclone: a no-movement window around landfall (`Scenario.halts`). No vehicle may be on the
move inside it; the planner schedules around it, the checker rejects plans that cross it, and
the simulator makes vehicles that are still out shelter in place until it ends. Roads fail
and new requests arrive just after landfall.

Families: `dev-flood`, `dev-cyclone` (building), `holdout-flood-surge`,
`holdout-cyclone-landfall` (benchmark only). Their definitions are frozen like the
earthquake ones.
"""

from __future__ import annotations

from .models import Edge, Halt, Need, Place, Scenario, ScenarioEvent, Team, Vehicle

FLOOD_FAMILIES = ["dev-flood", "holdout-flood-surge"]
CYCLONE_FAMILIES = ["dev-cyclone", "holdout-cyclone-landfall"]
UNIT = {"rescue": "crews", "medical": "teams", "food": "kits", "water": "litres"}


def apply_water_level(scn: Scenario) -> Scenario:
    """Turn the water-level timeline into the T+0 edge state plus closure/opening events."""
    by_id = {e.id: e for e in scn.edges}
    events = [e for e in scn.events if e.kind == "new_need"]
    for e in scn.edges:
        if e.mode != "road" or e.elevation_m is None:
            continue
        hit = next(((t, lvl) for t, lvl in scn.water_level if lvl > e.elevation_m), None)
        if hit is None:
            continue
        t, lvl = hit
        water = by_id.get(e.floods_to) if e.floods_to else None
        note = f"River at {lvl:.1f} m floods {e.name or e.id} (road level {e.elevation_m:.1f} m)"
        if t == 0:
            e.open = False
            if water:
                water.open = True
        else:
            events.append(ScenarioEvent(at=t, kind="close_route", edge_id=e.id, note=note))
            if water:
                events.append(ScenarioEvent(at=t, kind="open_route", edge_id=water.id,
                                            note=f"{water.name or water.id} now navigable by boat"))
    scn.events = sorted(events, key=lambda ev: (ev.at, ev.kind != "close_route"))
    return scn


def _flood_places() -> list[Place]:
    return [
        Place(id="DEPOT", name="District depot (high ground)", x=100, y=300, kind="depot", aliases=["depot"]),
        Place(id="J1", name="Bridge junction", x=260, y=390, kind="junction"),
        Place(id="A", name="Zone A - Kaveri Nagar (low-lying)", x=430, y=470,
              aliases=["kaveri nagar", "zone a", "ಕಾವೇರಿ ನಗರ", "कावेरी नगर"]),
        Place(id="B", name="Zone B - College relief camp", x=470, y=300,
              aliases=["relief camp", "college", "camp", "zone b", "ಕಾಲೇಜು", "कॉलेज"]),
        Place(id="C", name="Zone C - Riverside village", x=440, y=120,
              aliases=["riverside", "river village", "zone c", "ನದಿ ತೀರ", "नदी किनारे"]),
    ]


def _flood_edges(scale: dict[str, float] | None = None, elev: dict[str, float] | None = None) -> list[Edge]:
    s = scale or {}
    el = elev or {}

    def m(eid: str, base: float) -> float:
        return float(round(base * s.get(eid, 1.0)))

    return [
        Edge(id="E1", a="DEPOT", b="J1", minutes=m("E1", 20), name="Embankment road", elevation_m=5.0),
        Edge(id="E2", a="J1", b="A", minutes=m("E2", 15), name="Kaveri Nagar main road",
             elevation_m=el.get("E2", 2.0), floods_to="W2"),
        Edge(id="E3", a="J1", b="B", minutes=m("E3", 25), name="College road (raised)"),
        Edge(id="E4", a="DEPOT", b="C", minutes=m("E4", 35), name="River road",
             elevation_m=el.get("E4", 1.5), floods_to="W4"),
        Edge(id="E5", a="B", b="C", minutes=m("E5", 20), name="Village link road",
             elevation_m=el.get("E5", 1.7), floods_to="W5"),
        Edge(id="E6", a="A", b="B", minutes=m("E6", 18), name="Camp link road",
             elevation_m=el.get("E6", 2.4), floods_to="W6"),
        Edge(id="W0", a="DEPOT", b="J1", minutes=m("W0", 25), mode="water", name="River channel from boat launch"),
        Edge(id="W2", a="J1", b="A", minutes=m("W2", 20), mode="water", open=False, name="Flooded Kaveri Nagar streets"),
        Edge(id="W4", a="DEPOT", b="C", minutes=m("W4", 30), mode="water", open=False, name="Flooded river road"),
        Edge(id="W5", a="B", b="C", minutes=m("W5", 25), mode="water", open=False, name="Flooded village link"),
        Edge(id="W6", a="A", b="B", minutes=m("W6", 22), mode="water", open=False, name="Flooded camp link"),
    ]


def _flood_vehicles(boats: int = 2) -> list[Vehicle]:
    return [
        Vehicle(id="TRUCK-1", name="Large truck", vclass="large", capacity_kg=3000, seats=10),
        Vehicle(id="JEEP-1", name="Small vehicle", vclass="small", capacity_kg=800, seats=5),
    ] + [Vehicle(id=f"BOAT-{i + 1}", name=f"Rescue boat {i + 1}", vclass="boat", capacity_kg=400, seats=6)
         for i in range(boats)]


def _supplies(food: int, water: int):
    from .scenario import _supplies as sup
    return sup(food, water)


def flood_drill() -> Scenario:
    """Hand-written flood demo: rising river, roads turning into waterways, a late rescue surge."""
    needs = [
        Need(id="N-A1", zone="A", need_type="rescue", quantity=2, unit="crews", urgency="critical", deadline=120,
             note="Families on rooftops"),
        Need(id="N-C1", zone="C", need_type="rescue", quantity=1, unit="crews", urgency="critical", deadline=100,
             note="Village cut off by the river road; elderly residents"),
        Need(id="N-A2", zone="A", need_type="medical", quantity=1, unit="teams", urgency="high", deadline=240,
             note="Injured residents waiting at the temple"),
        Need(id="N-B1", zone="B", need_type="food", quantity=120, unit="kits", urgency="high", deadline=300,
             note="Relief camp food kits"),
        Need(id="N-C2", zone="C", need_type="water", quantity=1600, unit="litres", urgency="medium", deadline=420,
             note="Drinking water for the village"),
    ]
    events = [
        ScenarioEvent(at=160, kind="new_need", note="Rooftop rescue call from Kaveri Nagar",
                      need=Need(id="N-A3", zone="A", need_type="rescue", quantity=1, unit="crews",
                                urgency="critical", deadline=220, created_at=160,
                                note="Family on a rooftop, water still rising")),
        ScenarioEvent(at=200, kind="new_need", note="Village reports a boat capsized",
                      need=Need(id="N-C3", zone="C", need_type="rescue", quantity=1, unit="crews",
                                urgency="critical", deadline=260, created_at=200,
                                note="People in the water near the riverside village")),
    ]
    scn = Scenario(
        id="flood-drill-base", name="Flood drill: rising river", family="base-flood", seed=0, horizon=720,
        depot="DEPOT", places=_flood_places(),
        teams=[Team(id=f"R{i}", name=f"Rescue crew {i}", skills=["rescue"], size=4) for i in range(1, 6)]
        + [Team(id="M1", name="Medical team 1", skills=["medical"], size=3)],
        supplies=_supplies(food=150, water=2000), vehicles=_flood_vehicles(), edges=_flood_edges(),
        needs=needs, events=events,
        water_level=[(0, 1.8), (75, 2.1), (150, 2.5), (240, 2.8), (360, 2.6)],
    )
    return apply_water_level(scn)


def cyclone_drill() -> Scenario:
    """Hand-written cyclone demo: pre-landfall evacuation and stocking, a no-movement window,
    and post-landfall damage."""
    from .scenario import base_drill
    eq = base_drill()
    places = [p.model_copy() for p in eq.places]
    names = {"A": ("Zone A - Fishing hamlet (coast)", ["fishing hamlet", "hamlet", "coast", "zone a", "ಮೀನುಗಾರರ", "मछुआरों"]),
             "B": ("Zone B - Cyclone shelter", ["cyclone shelter", "shelter", "zone b", "ಆಶ್ರಯ", "आश्रय"]),
             "C": ("Zone C - Hill colony", ["hill colony", "zone c", "ಬೆಟ್ಟ", "पहाड़ी"])}
    for p in places:
        if p.id in names:
            p.name, p.aliases = names[p.id][0], names[p.id][1]
    needs = [
        Need(id="N-A1", zone="A", need_type="rescue", quantity=2, unit="crews", urgency="critical", deadline=95,
             note="Evacuate fishing families before landfall"),
        Need(id="N-B1", zone="B", need_type="food", quantity=120, unit="kits", urgency="high", deadline=100,
             note="Stock the shelter before landfall"),
        Need(id="N-B2", zone="B", need_type="water", quantity=600, unit="litres", urgency="high", deadline=100,
             note="Drinking water for the shelter before landfall"),
        Need(id="N-C1", zone="C", need_type="water", quantity=300, unit="litres", urgency="medium", deadline=360,
             note="Hill colony water"),
    ]
    events = [
        ScenarioEvent(at=190, kind="close_route", edge_id="E2", note="Trees down on the coast road after landfall"),
        ScenarioEvent(at=195, kind="new_need", note="Post-landfall rescue call",
                      need=Need(id="N-A2", zone="A", need_type="rescue", quantity=1, unit="crews",
                                urgency="critical", deadline=270, created_at=195,
                                note="House collapsed in the hamlet")),
        ScenarioEvent(at=200, kind="new_need", note="Shelter reports injuries",
                      need=Need(id="N-B3", zone="B", need_type="medical", quantity=1, unit="teams",
                                urgency="critical", deadline=280, created_at=200, note="Injured at the shelter")),
    ]
    return Scenario(
        id="cyclone-drill-base", name="Cyclone drill: landfall window", family="base-cyclone", seed=0, horizon=720,
        depot="DEPOT", places=places,
        teams=[Team(id=f"R{i}", name=f"Rescue crew {i}", skills=["rescue"], size=4) for i in range(1, 4)]
        + [Team(id=f"M{i}", name=f"Medical team {i}", skills=["medical"], size=3) for i in range(1, 3)],
        supplies=_supplies(food=150, water=1200),
        vehicles=[Vehicle(id="TRUCK-1", name="Large truck", vclass="large", capacity_kg=3000, seats=10),
                  Vehicle(id="JEEP-1", name="Small vehicle", vclass="small", capacity_kg=800, seats=5)],
        edges=[e.model_copy() for e in eq.edges], needs=needs, events=events,
        halts=[Halt(start=110, end=190, reason="Landfall: red alert, all vehicle movement suspended")],
    )


# ---------------------------------------------------------------- seeded variations

def _need(rng, k: int, zone: str, created: int, kind: str | None = None) -> Need:
    t = kind or str(rng.choice(["rescue", "medical", "food", "water"], p=[0.3, 0.2, 0.25, 0.25]))
    if t == "rescue":
        q, urg, dl = int(rng.integers(1, 3)), "critical", int(rng.integers(60, 120))
    elif t == "medical":
        q, urg, dl = 1, str(rng.choice(["critical", "high"])), int(rng.integers(90, 180))
    elif t == "food":
        q, urg, dl = int(rng.integers(4, 13)) * 10, str(rng.choice(["high", "medium"])), int(rng.integers(200, 420))
    else:
        q, urg, dl = int(rng.integers(2, 6)) * 100, str(rng.choice(["high", "medium"])), int(rng.integers(150, 360))
    return Need(id=f"N{k}", zone=zone, need_type=t, quantity=q, unit=UNIT[t], urgency=urg,
                deadline=created + dl, created_at=created)


def generate_flood(family: str, seed: int, rng) -> Scenario:
    surges = (1, 2) if family == "dev-flood" else (2, 4)
    scale = {eid: float(rng.uniform(0.8, 1.25)) for eid in ("E1", "E2", "E3", "E4", "E5", "E6", "W0", "W2", "W4", "W5", "W6")}
    elev = {"E2": float(rng.uniform(1.8, 2.3)), "E4": float(rng.uniform(1.4, 1.9)),
            "E5": float(rng.uniform(1.9, 2.6)), "E6": float(rng.uniform(2.2, 2.7))}
    level0, rate = float(rng.uniform(1.6, 2.0)), float(rng.uniform(0.15, 0.35))  # metres per hour
    levels = [(t, round(level0 + rate * t / 60, 2)) for t in range(0, 361, 30)]
    needs, k = [], 0
    for z in "ABC":
        for _ in range(int(rng.integers(1, 3))):
            k += 1
            needs.append(_need(rng, k, z, 0))
    events = []
    for _ in range(int(rng.integers(surges[0], surges[1] + 1))):
        k += 1
        t = int(rng.integers(120, 300))
        events.append(ScenarioEvent(at=t, kind="new_need",
                                    need=_need(rng, k, str(rng.choice(["A", "C"])), t, kind="rescue")))
    all_needs = needs + [e.need for e in events]
    crews = sum(n.quantity for n in all_needs if n.need_type == "rescue")
    f = float(rng.uniform(0.8, 1.2))
    food = sum(n.quantity for n in all_needs if n.need_type == "food")
    water = sum(n.quantity for n in all_needs if n.need_type == "water")
    scn = Scenario(
        id=f"flood-{family}-{seed}", name=f"Flood variation {family} #{seed}", family=family, seed=seed, horizon=720,
        depot="DEPOT", places=_flood_places(),
        teams=[Team(id=f"R{i}", name=f"Rescue crew {i}", skills=["rescue"], size=4)
               for i in range(1, max(2, crews - int(rng.integers(0, 2))) + 1)]
        + [Team(id=f"M{i}", name=f"Medical team {i}", skills=["medical"], size=3) for i in range(1, int(rng.integers(1, 3)) + 1)],
        supplies=_supplies(food=max(10, int(food * f)), water=max(100, int(water * f))),
        vehicles=_flood_vehicles(2), edges=_flood_edges(scale, elev), needs=needs, events=events,
        water_level=levels,
    )
    return apply_water_level(scn)


def generate_cyclone(family: str, seed: int, rng) -> Scenario:
    from .scenario import _BASE_EDGES, _ZONE_POS
    start = int(rng.integers(80, 160)) if family != "dev-cyclone" else 120
    length = int(rng.integers(60, 121))
    zones = list("ABCD")
    places = [Place(id="DEPOT", name="District depot", x=100, y=300, kind="depot"),
              Place(id="J1", name="NH junction", x=260, y=390, kind="junction"),
              Place(id="J2", name="Ring road junction", x=260, y=200, kind="junction")]
    places += [Place(id=z, name=_ZONE_POS[z][2], x=_ZONE_POS[z][0], y=_ZONE_POS[z][1], aliases=_ZONE_POS[z][3]) for z in zones]
    ids = {p.id for p in places}
    edges = [Edge(id=eid, a=a, b=b, minutes=float(round(m * rng.uniform(0.8, 1.25))))
             for eid, a, b, m in _BASE_EDGES if a in ids and b in ids]
    needs, k = [], 0
    for z in zones:  # pre-landfall: deadlines fall before or around landfall
        for _ in range(int(rng.integers(1, 3))):
            k += 1
            n = _need(rng, k, z, 0)
            n.deadline = min(n.deadline, start + int(rng.integers(-20, 60)))
            needs.append(n)
    end = start + length
    events = []
    closable = [e.id for e in edges if e.id not in ("E1", "E4")]
    for eid in rng.choice(closable, size=2, replace=False):
        events.append(ScenarioEvent(at=end, kind="close_route", edge_id=str(eid), note="Landfall damage"))
    for _ in range(int(rng.integers(1, 4))):
        k += 1
        t = end + int(rng.integers(0, 60))
        events.append(ScenarioEvent(at=t, kind="new_need", need=_need(rng, k, str(rng.choice(zones)), t)))
    events.sort(key=lambda e: e.at)
    all_needs = needs + [e.need for e in events if e.need]
    f = float(rng.uniform(0.8, 1.2))
    food = sum(n.quantity for n in all_needs if n.need_type == "food")
    water = sum(n.quantity for n in all_needs if n.need_type == "water")
    return Scenario(
        id=f"cyclone-{family}-{seed}", name=f"Cyclone variation {family} #{seed}", family=family, seed=seed,
        horizon=720, depot="DEPOT", places=places,
        teams=[Team(id=f"R{i}", name=f"Rescue crew {i}", skills=["rescue"], size=4) for i in range(1, int(rng.integers(2, 5)) + 1)]
        + [Team(id=f"M{i}", name=f"Medical team {i}", skills=["medical"], size=3) for i in range(1, int(rng.integers(1, 3)) + 1)],
        supplies=_supplies(food=max(10, int(food * f)), water=max(100, int(water * f))),
        vehicles=[Vehicle(id="TRUCK-1", name="Large truck", vclass="large", capacity_kg=3000, seats=10),
                  Vehicle(id="JEEP-1", name="Small vehicle", vclass="small", capacity_kg=800, seats=5)],
        edges=edges, needs=needs, events=events,
        halts=[Halt(start=start, end=end, reason="Landfall: all vehicle movement suspended")],
    )
