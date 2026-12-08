"""Drill authoring: an officer describes an exercise in plain words; Agnes turns it into a drill.

Agnes does not invent a map. It fills a small, closed schema on top of one of the three
hand-built hazard networks (earthquake, flood, cyclone): resource counts, stock, needs per
zone, timed road closures and, for a cyclone, the no-movement window. Every field is range-
checked by Pydantic, every road id must exist in the chosen network, and every need carries
a quote from the officer's text that is checked against it. The officer reviews the draft and
only then creates the drill; nothing is created from model output alone.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .agnes import AgnesClient, chat_json, parse_json_object
from .extraction import quote_in_report
from .models import NEED_UNIT, Halt, Need, Scenario, ScenarioEvent, Team, Vehicle
from .scenario import drill as template

AUTHOR_PROMPT_VERSION = "author-v1"

QTY_RANGE = {"rescue": (1, 4), "medical": (1, 3), "food": (10, 1000), "water": (50, 5000)}


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthoredNeed(_S):
    zone: Literal["A", "B", "C"]
    need_type: Literal["rescue", "medical", "food", "water"]
    quantity: int
    urgency: Literal["critical", "high", "medium", "low"]
    deadline_min: int = Field(ge=10, le=720)
    created_at: int = Field(default=0, ge=0, le=600)
    note: str = Field(default="", max_length=160)
    quote: str = Field(min_length=2, max_length=300)

    @model_validator(mode="after")
    def _ranges(self):
        lo, hi = QTY_RANGE[self.need_type]
        if not lo <= self.quantity <= hi:
            raise ValueError(f"{self.need_type} quantity {self.quantity} outside {lo}-{hi} {NEED_UNIT[self.need_type]}")
        if self.deadline_min <= self.created_at:
            raise ValueError("deadline must be after the request time")
        return self


class AuthoredClosure(_S):
    edge_id: str
    at: int = Field(ge=1, le=700)
    note: str = Field(default="", max_length=160)


class AuthoredHalt(_S):
    start: int = Field(ge=0, le=600)
    end: int = Field(ge=30, le=720)

    @model_validator(mode="after")
    def _len(self):
        if not 30 <= self.end - self.start <= 240:
            raise ValueError("a no-movement window must last 30-240 minutes")
        return self


class AuthoredDrill(_S):
    hazard: Literal["earthquake", "flood", "cyclone"]
    title: str = Field(min_length=3, max_length=80)
    rescue_crews: int = Field(ge=0, le=8)
    medical_teams: int = Field(ge=0, le=4)
    trucks: int = Field(ge=0, le=3)
    small_vehicles: int = Field(ge=0, le=3)
    boats: int = Field(default=0, ge=0, le=3)
    food_kits: int = Field(ge=0, le=2000)
    water_litres: int = Field(ge=0, le=10000)
    needs: list[AuthoredNeed] = Field(min_length=1, max_length=12)
    closures: list[AuthoredClosure] = Field(default_factory=list, max_length=6)
    halt: AuthoredHalt | None = None

    @model_validator(mode="after")
    def _hazard_rules(self):
        if self.boats and self.hazard != "flood":
            raise ValueError("boats are only part of the flood network")
        if self.halt and self.hazard != "cyclone":
            raise ValueError("a no-movement window belongs to a cyclone drill")
        if self.trucks + self.small_vehicles + self.boats == 0:
            raise ValueError("the drill needs at least one vehicle")
        return self


def network_card(hazard: str) -> dict:
    """What the model is told about a template network: zones and road ids it may close."""
    s = template(hazard)
    return {"zones": {z.id: z.name for z in s.zones()},
            "roads": {e.id: f"{e.name} ({e.a}-{e.b}, {e.mode})" for e in s.edges}}


AUTHOR_SYSTEM = """You turn an emergency officer's description of a TRAINING DRILL into a JSON drill specification.
Use only what the officer wrote; where they give no number use a modest default and do not add needs they did not describe.
Pick the hazard network: earthquake, flood or cyclone. Each has fixed zones A, B, C and fixed road ids (given below).
Return one JSON object with keys:
 hazard, title, rescue_crews, medical_teams, trucks, small_vehicles, boats (flood only, else 0), food_kits, water_litres,
 needs: [{zone, need_type (rescue|medical|food|water), quantity (rescue/medical: teams 1-4; food: kits; water: litres),
          urgency (critical|high|medium|low), deadline_min (minutes from drill start), created_at (minute the request arrives, 0 if at start),
          note, quote (the exact words from the officer's text this need comes from)}],
 closures: [{edge_id (one of the road ids), at (minute), note}],
 halt: {start, end} for a cyclone landfall no-movement window, or null.
Networks:
"""


def _prompt() -> str:
    return AUTHOR_SYSTEM + json.dumps({h: network_card(h) for h in ("earthquake", "flood", "cyclone")},
                                      ensure_ascii=False)


def parse(text: str) -> AuthoredDrill:
    try:
        return AuthoredDrill.model_validate(parse_json_object(text))
    except ValidationError as e:
        raise ValueError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:6])) from e


def review(draft: AuthoredDrill, text: str) -> list[str]:
    """Problems the officer must see before creating the drill (blocking ones start with 'BLOCK')."""
    issues = []
    roads = {e.id for e in template(draft.hazard).edges}
    for c in draft.closures:
        if c.edge_id not in roads:
            issues.append(f"BLOCK: road {c.edge_id} is not in the {draft.hazard} network")
    for i, n in enumerate(draft.needs):
        if not quote_in_report(n.quote, text):
            issues.append(f"Need {i + 1} ({n.need_type} in zone {n.zone}): its quote is not in your text; check it")
    if draft.hazard == "cyclone" and draft.halt is None:
        issues.append("Cyclone drill without a no-movement window")
    return issues


def author_with_agnes(client: AgnesClient, text: str) -> tuple[AuthoredDrill, dict]:
    draft, rec = chat_json(client, "author", AUTHOR_PROMPT_VERSION,
                           [{"role": "system", "content": _prompt()},
                            {"role": "user", "content": f"Officer's drill description:\n{text}"}],
                           parse=parse, max_tokens=2500)
    return draft, rec.to_dict()


def build(draft: AuthoredDrill) -> Scenario:
    """Scenario from the template network plus the reviewed draft."""
    base = template(draft.hazard)
    vehicles = [Vehicle(id=f"TRUCK-{i + 1}", name=f"Large truck {i + 1}", vclass="large", capacity_kg=3000, seats=10)
                for i in range(draft.trucks)]
    vehicles += [Vehicle(id=f"JEEP-{i + 1}", name=f"Small vehicle {i + 1}", vclass="small", capacity_kg=800, seats=5)
                 for i in range(draft.small_vehicles)]
    vehicles += [Vehicle(id=f"BOAT-{i + 1}", name=f"Rescue boat {i + 1}", vclass="boat", capacity_kg=400, seats=6)
                 for i in range(draft.boats)]
    teams = [Team(id=f"R{i + 1}", name=f"Rescue crew {i + 1}", skills=["rescue"], size=4) for i in range(draft.rescue_crews)]
    teams += [Team(id=f"M{i + 1}", name=f"Medical team {i + 1}", skills=["medical"], size=3) for i in range(draft.medical_teams)]
    needs, events = [], [e for e in base.events if e.kind != "new_need"]  # keep the network's own road/flood events
    for i, n in enumerate(draft.needs):
        need = Need(id=f"N-{n.zone}{i + 1}", zone=n.zone, need_type=n.need_type, quantity=n.quantity,
                    unit=NEED_UNIT[n.need_type], urgency=n.urgency, deadline=n.deadline_min, created_at=n.created_at,
                    note=n.note or n.quote)
        if n.created_at == 0:
            needs.append(need)
        else:
            events.append(ScenarioEvent(at=n.created_at, kind="new_need", need=need, note=n.note))
    if draft.hazard == "earthquake":
        events = [e for e in events if e.kind == "new_need"]  # the template's own closures are replaced by the draft's
    for c in draft.closures:
        events.append(ScenarioEvent(at=c.at, kind="close_route", edge_id=c.edge_id, note=c.note))
    from .scenario import _supplies
    return Scenario(
        id=f"authored-{draft.hazard}", name=f"Authored drill: {draft.title}", family=f"authored-{draft.hazard}", seed=0,
        horizon=720, depot=base.depot, places=base.places, teams=teams, supplies=_supplies(draft.food_kits, draft.water_litres),
        vehicles=vehicles, edges=base.edges, needs=needs, events=sorted(events, key=lambda e: e.at),
        halts=[Halt(start=draft.halt.start, end=draft.halt.end, reason="Landfall: all vehicle movement suspended")]
        if draft.halt else (base.halts if draft.hazard == "cyclone" else []),
        water_level=base.water_level,
    )
