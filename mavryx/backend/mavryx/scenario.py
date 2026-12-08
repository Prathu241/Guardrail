"""Synthetic earthquake drills.

`base_drill()` is the hand-written demo scenario from the build brief (Zones A, B, C).
`generate(family, seed)` produces seeded variations. Families are split into development
families (used while building) and held-out families (used only by the benchmark). The
family definitions below are frozen: changing them changes every benchmark number.
"""

from __future__ import annotations

import numpy as np

from .models import Edge, Need, Place, Scenario, ScenarioEvent, SupplyItem, Team, Vehicle
from .routing import shortest_path

DEV_FAMILIES = ["dev-standard", "dev-tight-stock"]
HELDOUT_FAMILIES = ["holdout-sparse-fleet", "holdout-many-zones", "holdout-late-surge"]
HAZARD_HELDOUT = {"flood": "holdout-flood-surge", "cyclone": "holdout-cyclone-landfall"}


def drill(hazard: str = "earthquake") -> Scenario:
    """The hand-written demo drill for a hazard."""
    from . import hazards
    return {"earthquake": base_drill, "flood": hazards.flood_drill, "cyclone": hazards.cyclone_drill}[hazard]()

_ZONE_POS = {
    "A": (430, 470, "Zone A - Shivaji Nagar", ["shivaji nagar", "zone a", "ಶಿವಾಜಿ ನಗರ", "शिवाजी नगर"]),
    "B": (470, 300, "Zone B - Govt. School Shelter", ["school shelter", "govt school", "government school", "zone b", "shelter", "ಶಾಲೆ", "स्कूल"]),
    "C": (440, 120, "Zone C - Hill Colony", ["hill colony", "zone c", "ಬೆಟ್ಟ", "पहाड़ी"]),
    "D": (300, 40, "Zone D - Quarry Road", ["quarry road", "zone d"]),
    "E": (300, 560, "Zone E - Lake View", ["lake view", "zone e"]),
}


def _supplies(food: int, water: int) -> list[SupplyItem]:
    return [
        SupplyItem(id="food_kits", name="Food kits", unit="kits", stock=food, kg_per_unit=8),
        SupplyItem(id="water_litres", name="Drinking water", unit="litres", stock=water, kg_per_unit=1),
    ]


def base_drill() -> Scenario:
    """The first prototype scenario from the build brief."""
    places = [
        Place(id="DEPOT", name="District depot", x=100, y=300, kind="depot", aliases=["depot"]),
        Place(id="J1", name="NH junction", x=260, y=390, kind="junction"),
        Place(id="J2", name="Ring road junction", x=260, y=200, kind="junction"),
    ] + [
        Place(id=z, name=_ZONE_POS[z][2], x=_ZONE_POS[z][0], y=_ZONE_POS[z][1], aliases=_ZONE_POS[z][3])
        for z in "ABC"
    ]
    edges = [
        Edge(id="E1", a="DEPOT", b="J1", minutes=20, name="NH-48 north"),
        Edge(id="E2", a="J1", b="A", minutes=15, name="Shivaji Nagar main road"),
        Edge(id="E3", a="J1", b="B", minutes=25, name="Old market bridge"),
        Edge(id="E4", a="DEPOT", b="J2", minutes=30, name="Ring road"),
        Edge(id="E5", a="J2", b="B", minutes=20, name="School road"),
        Edge(id="E6", a="J2", b="C", minutes=25, max_class="small", name="Hill lane (small vehicles only)"),
        Edge(id="E7", a="A", b="B", minutes=18, name="Link road"),
    ]
    needs = [
        Need(id="N-A1", zone="A", need_type="rescue", quantity=2, unit="crews", urgency="critical", deadline=90,
             note="People trapped under a collapsed building"),
        Need(id="N-A2", zone="A", need_type="medical", quantity=1, unit="teams", urgency="critical", deadline=120,
             note="Injured people at the collapse site"),
        Need(id="N-B1", zone="B", need_type="food", quantity=100, unit="kits", urgency="high", deadline=300,
             note="Shelter requesting food kits"),
        Need(id="N-C1", zone="C", need_type="water", quantity=500, unit="litres", urgency="high", deadline=240,
             note="Drinking water; reachable only by small vehicle"),
    ]
    events = [
        ScenarioEvent(at=45, kind="close_route", edge_id="E3", note="Aftershock damages the old market bridge"),
        ScenarioEvent(
            at=60, kind="new_need", note="Shelter reports an injured child",
            need=Need(id="N-B2", zone="B", need_type="medical", quantity=1, unit="teams", urgency="critical",
                      deadline=200, created_at=60, note="Injured child at the shelter"),
        ),
    ]
    return Scenario(
        id="eq-drill-base", name="Earthquake drill: three zones", family="base", seed=0, horizon=720,
        depot="DEPOT", places=places,
        teams=[
            Team(id="R1", name="Rescue crew 1", skills=["rescue"], size=4),
            Team(id="R2", name="Rescue crew 2", skills=["rescue"], size=4),
            Team(id="R3", name="Rescue crew 3", skills=["rescue"], size=4),
            Team(id="M1", name="Medical team 1", skills=["medical"], size=3),
        ],
        supplies=_supplies(food=150, water=1500),
        vehicles=[
            Vehicle(id="TRUCK-1", name="Large truck", vclass="large", capacity_kg=3000, seats=10),
            Vehicle(id="JEEP-1", name="Small vehicle", vclass="small", capacity_kg=800, seats=5),
        ],
        edges=edges, needs=needs, events=events,
    )


# ---------------------------------------------------------------- seeded variations

_FAMILY = {
    #                     zones  large small crews medics stock  closures new_needs  deadline_scale
    "dev-standard":         (3, 1, 1, (2, 3), (1, 2), (0.9, 1.3), 1, 1, 1.0),
    "dev-tight-stock":      (4, 1, 1, (2, 3), (1, 1), (0.5, 0.8), 1, 1, 1.0),
    "holdout-sparse-fleet": (4, 1, 1, (2, 3), (1, 1), (0.8, 1.1), 1, 2, 0.8),
    "holdout-many-zones":   (5, 1, 2, (3, 4), (1, 2), (0.7, 1.0), 2, 1, 1.0),
    "holdout-late-surge":   (4, 1, 1, (2, 4), (1, 2), (0.8, 1.2), 1, 3, 1.2),
}

_BASE_EDGES = [
    ("E1", "DEPOT", "J1", 20), ("E2", "J1", "A", 15), ("E3", "J1", "B", 25), ("E4", "DEPOT", "J2", 30),
    ("E5", "J2", "B", 20), ("E6", "J2", "C", 25), ("E7", "A", "B", 18), ("E8", "J2", "D", 22),
    ("E9", "C", "D", 15), ("E10", "J1", "E", 25), ("E11", "A", "E", 16),
]


def generate(family: str, seed: int) -> Scenario:
    from . import hazards
    if family in hazards.FLOOD_FAMILIES:
        return hazards.generate_flood(family, seed, np.random.default_rng(_stable_seed(family, seed)))
    if family in hazards.CYCLONE_FAMILIES:
        return hazards.generate_cyclone(family, seed, np.random.default_rng(_stable_seed(family, seed)))
    if family not in _FAMILY:
        raise ValueError(f"unknown scenario family {family!r}")
    n_zones, n_large, n_small, crews, medics, stock_f, n_close, n_new, dl_scale = _FAMILY[family]
    rng = np.random.default_rng(_stable_seed(family, seed))
    zones = list("ABCDE")[:n_zones]
    places = [
        Place(id="DEPOT", name="District depot", x=100, y=300, kind="depot"),
        Place(id="J1", name="NH junction", x=260, y=390, kind="junction"),
        Place(id="J2", name="Ring road junction", x=260, y=200, kind="junction"),
    ] + [Place(id=z, name=_ZONE_POS[z][2], x=_ZONE_POS[z][0], y=_ZONE_POS[z][1], aliases=_ZONE_POS[z][3]) for z in zones]
    ids = {p.id for p in places}
    edges = []
    for eid, a, b, m in _BASE_EDGES:
        if a in ids and b in ids:
            small_only = eid not in ("E1", "E4") and rng.random() < 0.25
            edges.append(Edge(id=eid, a=a, b=b, minutes=float(round(m * rng.uniform(0.7, 1.4))),
                              max_class="small" if small_only else "large"))
    # every zone must be reachable by a small vehicle (all edges allow small vehicles)
    teams = [Team(id=f"R{i + 1}", name=f"Rescue crew {i + 1}", skills=["rescue"], size=4)
             for i in range(int(rng.integers(crews[0], crews[1] + 1)))]
    teams += [Team(id=f"M{i + 1}", name=f"Medical team {i + 1}", skills=["medical"], size=3)
              for i in range(int(rng.integers(medics[0], medics[1] + 1)))]
    vehicles = [Vehicle(id=f"TRUCK-{i + 1}", name=f"Large truck {i + 1}", vclass="large", capacity_kg=3000, seats=10)
                for i in range(n_large)]
    vehicles += [Vehicle(id=f"JEEP-{i + 1}", name=f"Small vehicle {i + 1}", vclass="small", capacity_kg=800, seats=5)
                 for i in range(n_small)]

    needs: list[Need] = []
    k = 0

    def make_need(zone: str, created: int) -> Need:
        nonlocal k
        k += 1
        t = str(rng.choice(["rescue", "medical", "food", "water"], p=[0.3, 0.2, 0.25, 0.25]))
        if t == "rescue":
            q, urg, dl = int(rng.integers(1, 3)), "critical", int(rng.integers(70, 140))
        elif t == "medical":
            q, urg, dl = 1, str(rng.choice(["critical", "high"])), int(rng.integers(90, 180))
        elif t == "food":
            q, urg, dl = int(rng.integers(4, 13)) * 10, str(rng.choice(["high", "medium"])), int(rng.integers(200, 420))
        else:
            q, urg, dl = int(rng.integers(2, 9)) * 100, str(rng.choice(["high", "medium"])), int(rng.integers(150, 360))
        return Need(id=f"N{k}", zone=zone, need_type=t, quantity=q, unit={"rescue": "crews", "medical": "teams",
                    "food": "kits", "water": "litres"}[t], urgency=urg,
                    deadline=created + int(dl * dl_scale), created_at=created)

    for z in zones:
        for _ in range(int(rng.integers(1, 3))):
            needs.append(make_need(z, 0))
    events: list[ScenarioEvent] = []
    closable = [e.id for e in edges if e.id not in ("E1", "E4")]
    for eid in rng.choice(closable, size=min(n_close, len(closable)), replace=False):
        events.append(ScenarioEvent(at=int(rng.integers(20, 150)), kind="close_route", edge_id=str(eid)))
    for _ in range(n_new):
        t = int(rng.integers(30, 240))
        events.append(ScenarioEvent(at=t, kind="new_need", need=make_need(str(rng.choice(zones)), t)))
    events.sort(key=lambda e: e.at)

    all_needs = needs + [e.need for e in events if e.need]
    food = sum(n.quantity for n in all_needs if n.need_type == "food")
    water = sum(n.quantity for n in all_needs if n.need_type == "water")
    f = rng.uniform(*stock_f)
    scn = Scenario(
        id=f"eq-{family}-{seed}", name=f"Earthquake variation {family} #{seed}", family=family, seed=seed,
        horizon=720, depot="DEPOT", places=places, teams=teams,
        supplies=_supplies(food=max(10, int(food * f)), water=max(100, int(water * f))),
        vehicles=vehicles, edges=edges, needs=needs, events=events,
    )
    for z in zones:  # sanity: generator invariant
        assert shortest_path(scn.edges, "DEPOT", z, "small")[1], f"zone {z} unreachable"
    return scn


def _stable_seed(family: str, seed: int) -> int:
    h = 2166136261
    for ch in f"{family}:{seed}".encode():
        h = ((h ^ ch) * 16777619) % (2**32)
    return h
