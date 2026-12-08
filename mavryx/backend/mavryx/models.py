"""Typed records shared by the planner, baseline, checker, simulator and API.

Time is measured in whole minutes from the start of the drill (T+0).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Skill = Literal["rescue", "medical"]
NeedType = Literal["rescue", "medical", "food", "water"]
Urgency = Literal["critical", "high", "medium", "low"]
VehicleClass = Literal["small", "large", "boat"]

URGENCY_WEIGHT: dict[str, int] = {"critical": 10, "high": 5, "medium": 2, "low": 1}
URGENCY_RANK: dict[str, int] = {"critical": 0, "high": 1, "medium": 2, "low": 3}

# Which skill a personnel need requires, and which stock item a supply need draws on.
NEED_SKILL: dict[str, str] = {"rescue": "rescue", "medical": "medical"}
NEED_SUPPLY: dict[str, str] = {"food": "food_kits", "water": "water_litres"}
NEED_UNIT: dict[str, str] = {"rescue": "crews", "medical": "teams", "food": "kits", "water": "litres"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Place(Strict):
    id: str
    name: str
    x: float
    y: float
    aliases: list[str] = Field(default_factory=list)
    kind: Literal["depot", "zone", "junction"] = "zone"


class Team(Strict):
    id: str
    name: str
    skills: list[Skill]
    size: int = Field(ge=1, description="seats the team occupies in a vehicle")
    available_from: int = 0


class SupplyItem(Strict):
    id: str
    name: str
    unit: str
    stock: int = Field(ge=0)
    kg_per_unit: float = Field(gt=0)


class Vehicle(Strict):
    id: str
    name: str
    vclass: VehicleClass
    capacity_kg: float = Field(gt=0)
    seats: int = Field(ge=0)
    speed_factor: float = Field(default=1.0, gt=0, description="travel time multiplier; 1.0 = nominal")
    available_from: int = 0


class Edge(Strict):
    id: str
    a: str
    b: str
    minutes: float = Field(gt=0)
    max_class: Literal["small", "large"] = "large"  # "small": only small road vehicles can pass
    open: bool = True  # state at T+0; events change it
    name: str = ""
    mode: Literal["road", "water"] = "road"  # water: boats only (flooded streets, channels)
    elevation_m: float | None = None  # flood layer: the road floods when the water level exceeds this
    floods_to: str | None = None  # flood layer: the water edge that opens when this road floods


def passable(edge: Edge, vclass: str) -> bool:
    """Vehicle-class rule shared by planner routing; the checker and simulator restate it."""
    if edge.mode == "water":
        return vclass == "boat"
    if vclass == "boat":
        return False
    return not (edge.max_class == "small" and vclass != "small")


class Halt(Strict):
    """Hazard rule (cyclone): no vehicle may be on the move between start and end."""
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    reason: str = ""


class Need(Strict):
    id: str
    zone: str
    need_type: NeedType
    quantity: int = Field(ge=1)
    unit: str
    urgency: Urgency
    deadline: int = Field(ge=0, description="minute by which the need should be met")
    created_at: int = 0
    source_claims: list[str] = Field(default_factory=list)
    note: str = ""


class ScenarioEvent(Strict):
    at: int = Field(ge=0)
    kind: Literal["close_route", "open_route", "new_need"]
    edge_id: str | None = None
    need: Need | None = None
    note: str = ""


class Scenario(Strict):
    id: str
    name: str
    hazard: Literal["earthquake", "flood", "cyclone"] = "earthquake"
    family: str = "base"
    seed: int = 0
    horizon: int = 720
    depot: str
    places: list[Place]
    teams: list[Team]
    supplies: list[SupplyItem]
    vehicles: list[Vehicle]
    edges: list[Edge]
    needs: list[Need]
    events: list[ScenarioEvent] = Field(default_factory=list)
    unload_minutes: int = 15
    team_drop_minutes: int = 5
    synthetic: bool = True
    halts: list[Halt] = Field(default_factory=list)
    water_level: list[tuple[int, float]] = Field(default_factory=list)  # flood layer: (minute, metres)

    def initially_closed(self) -> set[str]:
        return {e.id for e in self.edges if not e.open}

    def place(self, pid: str) -> Place:
        return next(p for p in self.places if p.id == pid)

    def zones(self) -> list[Place]:
        return [p for p in self.places if p.kind == "zone"]

    def supply(self, sid: str) -> SupplyItem:
        return next(s for s in self.supplies if s.id == sid)


# ---------------------------------------------------------------- plans


class Allocation(Strict):
    need_id: str
    team_ids: list[str] = Field(default_factory=list)
    quantity: int = Field(ge=0, description="units of supply, or number of teams for personnel needs")


class Trip(Strict):
    id: str
    vehicle_id: str
    zone: str
    depart: int = Field(ge=0)
    arrive: int = Field(ge=0)
    return_at: int = Field(ge=0)
    team_ids: list[str] = Field(default_factory=list)
    cargo: dict[str, int] = Field(default_factory=dict)
    allocations: list[Allocation] = Field(default_factory=list)
    path: list[str] = Field(default_factory=list)
    frozen: bool = False  # departed before the replan: kept as-is


class NeedOutcome(Strict):
    need_id: str
    zone: str
    need_type: NeedType
    urgency: Urgency
    requested: int
    planned: int
    planned_on_time: int
    first_arrival: int | None
    deadline: int
    status: Literal["covered", "late", "partial", "unmet"]
    reason: str = ""


class Plan(Strict):
    id: str
    scenario_id: str
    policy: Literal["mavryx", "mavryx_reserve", "urgency_first", "officer_edit"]
    planned_at: int = 0
    trips: list[Trip]
    outcomes: list[NeedOutcome] = Field(default_factory=list)
    solver_status: str = ""
    solve_ms: float = 0.0
    objective: float | None = None
    notes: list[str] = Field(default_factory=list)


class Violation(Strict):
    code: str
    message: str
    trip_id: str | None = None


class CheckResult(Strict):
    ok: bool
    violations: list[Violation]
    warnings: list[str] = Field(default_factory=list)
