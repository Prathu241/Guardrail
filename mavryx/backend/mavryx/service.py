"""The officer workflow: drill -> reports -> claims -> review -> plan -> compare -> approve -> replay.

Nothing proposed by Agnes reaches the planner until the officer confirms it, and no plan is
approved for simulation while the checker reports a violation.
"""

from __future__ import annotations

import json
from importlib import resources

from . import authoring, baseline, planner
from .agnes import AgnesClient, AgnesError
from .authoring import AUTHOR_PROMPT_VERSION
from .checker import check
from .config import Settings
from .explain import EXPLAIN_PROMPT_VERSION, explain
from .extraction import EXTRACT_PROMPT_VERSION, REQUIRED_FIELDS, extract_with_agnes, extract_with_rules, quote_in_report
from .models import NEED_UNIT, Allocation, Need, Plan, Scenario, ScenarioEvent, Trip
from .planning import build_input, evaluate, service_minutes
from .reconcile import RECONCILE_PROMPT_VERSION, deterministic, merge, with_agnes
from .routing import travel_minutes
from .scenario import drill as drill_for
from .scenario import generate
from .simulator import simulate
from .store import Store, new_id

HAZARD_OF = {"base": "earthquake", "earthquake": "earthquake", "flood": "flood", "cyclone": "cyclone"}

DEFAULT_DEADLINE = {"critical": 90, "high": 240, "medium": 480, "low": 720}
PROMPT_VERSIONS = {"extract": EXTRACT_PROMPT_VERSION, "reconcile": RECONCILE_PROMPT_VERSION, "explain": EXPLAIN_PROMPT_VERSION,
                   "author": AUTHOR_PROMPT_VERSION}


class WorkflowError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def demo_reports() -> list[dict]:
    return json.loads(resources.files("mavryx.data").joinpath("demo_reports.json").read_text())["reports"]


class Service:
    def __init__(self, settings: Settings, store: Store | None = None, transport=None):
        self.settings = settings
        self.store = store or Store(settings.db_path)
        self.transport = transport
        self.fault = "none"

    # ------------------------------------------------------------ helpers
    def client(self, drill_id: str | None) -> AgnesClient:
        c = AgnesClient(self.settings, transport=self.transport,
                        on_call=lambda rec: self.store.log_call(drill_id, rec.to_dict()))
        c.set_fault(self.fault)
        return c

    def drill(self, drill_id: str) -> dict:
        d = self.store.get(drill_id, "drill")
        if d is None:
            raise WorkflowError(f"Drill {drill_id} not found", 404)
        return d

    def scenario(self, d: dict) -> Scenario:
        return Scenario.model_validate(d["scenario"])

    def _get(self, rid: str, kind: str) -> dict:
        r = self.store.get(rid, kind)
        if r is None:
            raise WorkflowError(f"{kind} {rid} not found", 404)
        return r

    # ------------------------------------------------------------ drills
    def create_drill(self, scenario: str = "base", family: str | None = None, seed: int = 0,
                     preconfirmed: str = "partial") -> dict:
        """scenario: base (earthquake), flood, cyclone, or variation (a seeded family)."""
        hazard = HAZARD_OF.get(scenario)
        if hazard:
            scn = drill_for(hazard)
        else:
            scn = generate(family or "dev-standard", seed)
            hazard = "flood" if scn.id.startswith("flood") else "cyclone" if scn.id.startswith("cyclone") else "earthquake"
        did = new_id("drill")
        if scenario in HAZARD_OF and preconfirmed == "partial":
            # Zone A arrives as live reports during the demo; B and C were confirmed earlier in the drill
            needs = [n for n in scn.needs if n.zone in ("B", "C")]
        elif preconfirmed == "none":
            needs = []
        else:
            needs = list(scn.needs)
        for n in needs:
            n.note = (n.note + " " if n.note else "") + "(pre-confirmed in the drill script)"
        d = {"id": did, "name": scn.name, "hazard": hazard, "scenario": scn.model_dump(), "clock": 0,
             "closed": sorted(scn.initially_closed()),
             "needs": [n.model_dump() for n in needs], "approved_plan_id": None, "event_log": [],
             "applied_events": []}
        self.store.put("drill", d, did)
        self.store.decide(did, did, "drill_created", detail={"scenario": scn.id, "preconfirmed": preconfirmed})
        return d

    # ------------------------------------------------------------ drill authoring (Agnes drafts, officer creates)
    def author_draft(self, text: str) -> dict:
        text = (text or "").strip()
        if len(text) < 20:
            raise WorkflowError("Describe the drill in at least a sentence")
        rec = {"id": new_id("draft"), "text": text, "status": "draft", "model": self.settings.agnes_model,
               "prompt_version": AUTHOR_PROMPT_VERSION, "draft": None, "issues": [], "error": None}
        try:
            draft, _ = authoring.author_with_agnes(self.client(None), text)
            rec["draft"] = draft.model_dump()
            rec["issues"] = authoring.review(draft, text)
        except AgnesError as e:
            rec["error"] = {"kind": e.kind, "detail": e.detail,
                            "fallback": "Start from a built-in drill (earthquake, flood or cyclone) instead"}
        return self.store.put("draft", rec)

    def create_from_draft(self, draft_id: str, edited: dict | None = None) -> dict:
        rec = self._get(draft_id, "draft")
        raw = edited if edited is not None else rec["draft"]
        if raw is None:
            raise WorkflowError("This draft has no valid specification; Agnes failed. Edit it or start from a built-in drill")
        try:
            draft = authoring.AuthoredDrill.model_validate(raw)
        except Exception as e:  # pydantic ValidationError
            raise WorkflowError(f"Draft is not valid: {e}") from e
        issues = authoring.review(draft, rec["text"])
        if any(i.startswith("BLOCK") for i in issues):
            raise WorkflowError("; ".join(i for i in issues if i.startswith("BLOCK")))
        scn = authoring.build(draft)
        did = new_id("drill")
        d = {"id": did, "name": scn.name, "hazard": draft.hazard, "scenario": scn.model_dump(), "clock": 0,
             "closed": sorted(scn.initially_closed()), "needs": [n.model_dump() for n in scn.needs],
             "approved_plan_id": None, "event_log": [], "applied_events": [], "authored_from": draft_id}
        self.store.put("drill", d, did)
        self.store.decide(did, did, "drill_created", detail={"scenario": scn.id, "authored_from": draft_id,
                          "edited_by_officer": edited is not None, "issues_shown": issues})
        rec["status"], rec["drill_id"] = "created", did
        self.store.put("draft", rec)
        return d

    def state(self, drill_id: str) -> dict:
        d = self.drill(drill_id)
        scn = self.scenario(d)
        upcoming = [e.model_dump() for i, e in enumerate(scn.events) if i not in d["applied_events"]]
        return {
            "drill": d, "upcoming_events": upcoming,
            "reports": self.store.list(drill_id, "report"),
            "claims": self.store.list(drill_id, "claim"),
            "conflicts": self.store.list(drill_id, "conflict"),
            "plans": self.store.list(drill_id, "plan"),
            "sims": self.store.list(drill_id, "sim"),
            "decisions": self.store.decisions(drill_id),
            "agnes_calls": self.store.calls(drill_id),
        }

    # ------------------------------------------------------------ reports and claims
    def add_report(self, drill_id: str, text: str, source: str = "", received_at: int | None = None) -> dict:
        d = self.drill(drill_id)
        text = (text or "").strip()
        if not text:
            raise WorkflowError("The report is empty")
        if len(text) > 4000:
            raise WorkflowError("Reports are limited to 4000 characters")
        r = {"id": new_id("rep"), "text": text, "source": source[:200],
             "received_at": d["clock"] if received_at is None else int(received_at), "extraction": None}
        return self.store.put("report", r, drill_id)

    def extract(self, report_id: str, mode: str = "agnes") -> dict:
        rep = self._get(report_id, "report")
        drill_id = self.store.drill_of(report_id)
        scn = self.scenario(self.drill(drill_id))
        if mode == "rules":
            records, err = extract_with_rules(scn, rep["text"]), None
            source = "rules"
        else:
            source = "agnes"
            try:
                records, rec = extract_with_agnes(self.client(drill_id), scn, rep["text"])
                err = None
            except AgnesError as e:
                rep["extraction"] = {"mode": "agnes", "status": "error", "kind": e.kind, "error": e.detail,
                                     "fallback": "Enter the claim manually (reviewed manual entry)"}
                self.store.put("report", rep, drill_id)
                return {"report": rep, "claims": [], "error": rep["extraction"]}
        claims = []
        for r in records:
            c = {"id": new_id("clm"), "report_id": report_id, "source": source, "status": "needs_review", **r,
                 "model": self.settings.agnes_model if source == "agnes" else None,
                 "prompt_version": EXTRACT_PROMPT_VERSION if source == "agnes" else None}
            claims.append(self.store.put("claim", c, drill_id))
        rep["extraction"] = {"mode": source, "status": "ok", "claims": len(claims),
                             "note": None if records else "No request for help found in this report"}
        self.store.put("report", rep, drill_id)
        self.store.decide(drill_id, report_id, f"extracted_{source}", detail={"claims": [c["id"] for c in claims]},
                          actor="agnes" if source == "agnes" else "rules")
        return {"report": rep, "claims": claims, "error": err}

    def manual_claim(self, report_id: str, fields: dict, quote: str | None = None) -> dict:
        rep = self._get(report_id, "report")
        drill_id = self.store.drill_of(report_id)
        c = {"id": new_id("clm"), "report_id": report_id, "source": "manual", "status": "needs_review",
             "fields": {}, "quote": quote or None, "quote_english": None,
             "quote_found": quote_in_report(quote, rep["text"]) if quote else None,
             "missing": [], "flags": ["Entered manually by the officer"], "raw": None}
        self._apply_fields(c, fields, drill_id)
        if quote and not c["quote_found"]:
            c["flags"].append("Quote not found in the report")
        self.store.put("claim", c, drill_id)
        self.store.decide(drill_id, c["id"], "manual_claim", detail=c["fields"])
        return c

    def _apply_fields(self, c: dict, fields: dict, drill_id: str) -> None:
        scn = self.scenario(self.drill(drill_id))
        allowed = {"zone_id", "need_type", "quantity", "urgency", "deadline", "location_text", "time_text",
                   "people_affected"}
        bad = set(fields) - allowed
        if bad:
            raise WorkflowError(f"Unknown fields: {sorted(bad)}")
        f = dict(c.get("fields") or {})
        f.update(fields)
        if f.get("zone_id") is not None and f["zone_id"] not in {z.id for z in scn.zones()}:
            raise WorkflowError(f"Zone {f['zone_id']} is not in this drill")
        if f.get("need_type") is not None and f["need_type"] not in NEED_UNIT:
            raise WorkflowError(f"Unknown need type {f['need_type']}")
        if f.get("urgency") is not None and f["urgency"] not in DEFAULT_DEADLINE:
            raise WorkflowError(f"Unknown urgency {f['urgency']}")
        for k in ("quantity", "people_affected", "deadline"):
            if f.get(k) is not None:
                try:
                    f[k] = int(f[k])
                except (TypeError, ValueError) as e:
                    raise WorkflowError(f"{k} must be a whole number") from e
                if f[k] < (1 if k == "quantity" else 0):
                    raise WorkflowError(f"{k} is out of range")
        f["unit"] = NEED_UNIT.get(f.get("need_type") or "", None)
        c["fields"] = f
        c["missing"] = [k for k in REQUIRED_FIELDS if f.get(k) is None]

    def edit_claim(self, claim_id: str, fields: dict) -> dict:
        c = self._get(claim_id, "claim")
        if c["status"] != "needs_review":
            raise WorkflowError(f"Claim is {c['status']}; only claims under review can be edited")
        drill_id = self.store.drill_of(claim_id)
        before = dict(c["fields"])
        self._apply_fields(c, fields, drill_id)
        c.setdefault("officer_edits", []).append({k: [before.get(k), c["fields"].get(k)] for k in fields})
        self.store.put("claim", c, drill_id)
        self.store.decide(drill_id, claim_id, "claim_edited", detail=fields)
        return c

    def confirm_claim(self, claim_id: str, deadline: int | None = None, note: str = "") -> dict:
        c = self._get(claim_id, "claim")
        drill_id = self.store.drill_of(claim_id)
        d = self.drill(drill_id)
        if c["status"] != "needs_review":
            raise WorkflowError(f"Claim is already {c['status']}")
        if c["missing"]:
            raise WorkflowError(f"Officer input needed before confirming: {', '.join(c['missing'])}")
        if c["source"] != "manual" and not c["quote_found"]:
            raise WorkflowError("The supporting quote is not in the report; reject it or enter the claim manually")
        open_conf = [k for k in self.store.list(drill_id, "conflict") if k["status"] == "open" and claim_id in k["claim_ids"]]
        if open_conf:
            raise WorkflowError("This claim is in an unresolved conflict; resolve it first")
        rep = self._get(c["report_id"], "report")
        f = c["fields"]
        dl = deadline if deadline is not None else f.get("deadline")
        dl = int(dl) if dl is not None else rep["received_at"] + DEFAULT_DEADLINE[f["urgency"]]
        need = Need(id=f"N-{claim_id[4:]}", zone=f["zone_id"], need_type=f["need_type"], quantity=f["quantity"],
                    unit=NEED_UNIT[f["need_type"]], urgency=f["urgency"], deadline=dl, created_at=rep["received_at"],
                    source_claims=[claim_id], note=(c.get("quote_english") or c.get("quote") or "")[:200])
        d["needs"].append(need.model_dump())
        self.store.put("drill", d, drill_id)
        c["status"], c["need_id"] = "confirmed", need.id
        self.store.put("claim", c, drill_id)
        self.store.decide(drill_id, claim_id, "claim_confirmed", note, detail=need.model_dump())
        return {"claim": c, "need": need.model_dump()}

    def reject_claim(self, claim_id: str, note: str = "") -> dict:
        c = self._get(claim_id, "claim")
        drill_id = self.store.drill_of(claim_id)
        if c["status"] != "needs_review":
            raise WorkflowError(f"Claim is already {c['status']}")
        c["status"] = "rejected"
        self.store.put("claim", c, drill_id)
        self.store.decide(drill_id, claim_id, "claim_rejected", note)
        return c

    def remove_need(self, drill_id: str, need_id: str, note: str = "") -> dict:
        d = self.drill(drill_id)
        before = len(d["needs"])
        d["needs"] = [n for n in d["needs"] if n["id"] != need_id]
        if len(d["needs"]) == before:
            raise WorkflowError(f"Need {need_id} not found", 404)
        self.store.put("drill", d, drill_id)
        self.store.decide(drill_id, need_id, "need_removed", note)
        return d

    # ------------------------------------------------------------ reconciliation
    def reconcile(self, drill_id: str, use_agnes: bool = True) -> dict:
        claims = [c for c in self.store.list(drill_id, "claim") if c["status"] in ("needs_review", "confirmed")]
        links = deterministic(claims)
        error = None
        if use_agnes and len(claims) >= 2:
            try:
                ag, _ = with_agnes(self.client(drill_id), claims)
                links = merge(links, ag)
            except AgnesError as e:
                error = {"kind": e.kind, "error": e.detail, "fallback": "Deterministic checks only"}
        existing = {tuple(sorted(k["claim_ids"])): k for k in self.store.list(drill_id, "conflict")}
        created = []
        for lk in links:
            key = tuple(sorted(lk["claim_ids"]))
            if key in existing:
                continue
            k = {"id": new_id("cfl"), **lk, "status": "open", "resolution": None}
            created.append(self.store.put("conflict", k, drill_id))
        return {"created": created, "error": error}

    def resolve_conflict(self, conflict_id: str, action: str, keep_claim_id: str | None = None, note: str = "") -> dict:
        k = self._get(conflict_id, "conflict")
        drill_id = self.store.drill_of(conflict_id)
        if k["status"] != "open":
            raise WorkflowError("Conflict is already resolved")
        if action == "keep_one":
            if keep_claim_id not in k["claim_ids"]:
                raise WorkflowError("keep_claim_id must be one of the conflicting claims")
            for cid in k["claim_ids"]:
                if cid != keep_claim_id:
                    c = self._get(cid, "claim")
                    if c["status"] == "needs_review":
                        c["status"] = "rejected"
                        c.setdefault("flags", []).append(f"Superseded by {keep_claim_id} (conflict {conflict_id})")
                        self.store.put("claim", c, drill_id)
        elif action not in ("both_valid", "reject_all"):
            raise WorkflowError("action must be keep_one, both_valid or reject_all")
        if action == "reject_all":
            for cid in k["claim_ids"]:
                c = self._get(cid, "claim")
                if c["status"] == "needs_review":
                    c["status"] = "rejected"
                    self.store.put("claim", c, drill_id)
        k["status"], k["resolution"] = "resolved", {"action": action, "keep": keep_claim_id, "note": note}
        self.store.put("conflict", k, drill_id)
        self.store.decide(drill_id, conflict_id, f"conflict_{action}", note, detail={"keep": keep_claim_id})
        return k

    # ------------------------------------------------------------ planning
    def _frozen(self, d: dict) -> list[Trip]:
        if not d["approved_plan_id"]:
            return []
        p = Plan.model_validate(self._get(d["approved_plan_id"], "plan")["plan"])
        out = []
        for t in p.trips:
            if t.depart < d["clock"]:
                ft = t.model_copy(deep=True)
                ft.frozen = True
                out.append(ft)
        return out

    def _input(self, d: dict):
        scn = self.scenario(d)
        needs = [Need.model_validate(n) for n in d["needs"]]
        return build_input(scn, now=d["clock"], closed=set(d["closed"]), needs=needs, frozen=self._frozen(d))

    def _save_plan(self, drill_id: str, plan: Plan, pi, pair_id: str | None = None, parent: str | None = None) -> dict:
        cr = check(pi.scenario, plan, needs=pi.needs, closed=pi.closed)
        rec = {"id": new_id("plan"), "plan": plan.model_dump(), "check": cr.model_dump(), "status": "draft",
               "clock": pi.now, "closed": sorted(pi.closed), "pair_id": pair_id, "parent": parent,
               "needs": [n.model_dump() for n in pi.needs]}
        return self.store.put("plan", rec, drill_id)

    def generate_plans(self, drill_id: str, reserve_vehicle: str | None = None, reserve_until: int | None = None) -> dict:
        """MAVRYX plan plus the paired urgency-first plan. With reserve_vehicle, the officer holds that
        vehicle back for critical requests until reserve_until (the flood 'keep a boat in reserve' call)."""
        d = self.drill(drill_id)
        pi = self._input(d)
        if not pi.needs:
            raise WorkflowError("No confirmed needs to plan for: confirm at least one claim")
        reserve = None
        if reserve_vehicle:
            if reserve_vehicle not in {v.id for v in pi.scenario.vehicles}:
                raise WorkflowError(f"Unknown vehicle {reserve_vehicle}", 404)
            until = reserve_until if reserve_until is not None else d["clock"] + 240
            if until <= d["clock"]:
                raise WorkflowError("The reserve must last past the current drill time")
            reserve = {reserve_vehicle: min(until, pi.scenario.horizon)}
        mp = planner.plan(pi, max_seconds=self.settings.solver_seconds, reserve=reserve)
        bp = baseline.plan(self._input(d))
        m = self._save_plan(drill_id, mp, pi)
        b = self._save_plan(drill_id, bp, pi, pair_id=m["id"])
        m["pair_id"] = b["id"]
        self.store.put("plan", m, drill_id)
        self.store.decide(drill_id, m["id"], "plans_generated", detail={"mavryx": m["id"], "urgency_first": b["id"],
                          "clock": d["clock"], "solver": mp.solver_status, "solve_ms": mp.solve_ms,
                          "reserve": reserve}, actor="system")
        return {"mavryx": m, "urgency_first": b}

    def edit_plan(self, plan_id: str, trips: list[dict], note: str = "") -> dict:
        """Officer edit. Times and routes are recomputed from the road network; the checker judges the rest."""
        src = self._get(plan_id, "plan")
        drill_id = self.store.drill_of(plan_id)
        d = self.drill(drill_id)
        pi = self._input(d)
        scn = pi.scenario
        new_trips = [t for t in pi.frozen]
        for i, raw in enumerate(trips):
            if raw.get("frozen"):
                continue
            try:
                vid, zone, dep = raw["vehicle_id"], raw["zone"], int(raw["depart"])
                allocs = [Allocation.model_validate(a) for a in raw.get("allocations", [])]
            except (KeyError, TypeError, ValueError) as e:
                raise WorkflowError(f"Trip {i + 1}: {e}") from e
            veh = next((v for v in scn.vehicles if v.id == vid), None)
            if veh is None:
                raise WorkflowError(f"Trip {i + 1}: unknown vehicle {vid}")
            tt, path = travel_minutes(scn, veh, zone, pi.closed) if zone in {z.id for z in scn.zones()} else (None, [])
            needs = {n.id: n for n in pi.needs}
            cargo: dict[str, int] = {}
            team_ids: list[str] = []
            for a in allocs:
                n = needs.get(a.need_id)
                if n is not None and n.need_type in ("food", "water"):
                    sid = "food_kits" if n.need_type == "food" else "water_litres"
                    cargo[sid] = cargo.get(sid, 0) + a.quantity
                team_ids += a.team_ids
            if tt is None:  # unreachable: keep the officer's trip so the checker can explain why
                tt_eff, path = 0, raw.get("path") or [scn.depot, zone]
            else:
                tt_eff = tt
            arrive = dep + tt_eff
            new_trips.append(Trip(id=raw.get("id") or f"E-{vid}-{i + 1}", vehicle_id=vid, zone=zone, depart=dep,
                                  arrive=arrive, return_at=arrive + service_minutes(scn, bool(cargo), bool(team_ids)) + tt_eff,
                                  team_ids=team_ids, cargo=cargo, allocations=allocs, path=path))
        p = Plan(id=f"P-edit-{plan_id}", scenario_id=scn.id, policy="officer_edit", planned_at=pi.now,
                 trips=sorted(new_trips, key=lambda t: (t.depart, t.vehicle_id)),
                 solver_status="OFFICER_EDIT", notes=[note] if note else [])
        p.outcomes = evaluate(pi, p.trips)
        rec = self._save_plan(drill_id, p, pi, pair_id=src.get("pair_id"), parent=plan_id)
        self.store.decide(drill_id, rec["id"], "plan_edited", note, detail={"from": plan_id, "ok": rec["check"]["ok"]})
        return rec

    def decide_plan(self, plan_id: str, decision: str, note: str = "") -> dict:
        rec = self._get(plan_id, "plan")
        drill_id = self.store.drill_of(plan_id)
        d = self.drill(drill_id)
        if rec["status"] != "draft":
            raise WorkflowError(f"Plan is already {rec['status']}")
        if decision == "approve":
            if not rec["check"]["ok"]:
                raise WorkflowError("The checker found violations; this plan cannot be approved")
            if rec["clock"] != d["clock"]:
                raise WorkflowError(f"Plan was made at T+{rec['clock']} but the drill clock is T+{d['clock']}: replan first")
            if d["approved_plan_id"]:
                old = self._get(d["approved_plan_id"], "plan")
                old["status"] = "superseded"
                self.store.put("plan", old, drill_id)
            rec["status"] = "approved"
            d["approved_plan_id"] = plan_id
            self.store.put("drill", d, drill_id)
        elif decision == "reject":
            rec["status"] = "rejected"
        else:
            raise WorkflowError("decision must be approve or reject")
        rec["decision_note"] = note
        self.store.put("plan", rec, drill_id)
        self.store.decide(drill_id, plan_id, f"plan_{decision}d", note)
        return rec

    # ------------------------------------------------------------ clock and events
    def advance(self, drill_id: str, to: int) -> dict:
        d = self.drill(drill_id)
        scn = self.scenario(d)
        if to < d["clock"]:
            raise WorkflowError("The drill clock cannot go backwards")
        if to > scn.horizon:
            raise WorkflowError(f"The drill ends at T+{scn.horizon}")
        happened = []
        reports = {r.get("scenario_event_need"): r for r in demo_reports()
                   if r.get("scenario_event_need") and r.get("drill", "earthquake") == d.get("hazard", "earthquake")}
        for i, e in enumerate(scn.events):
            if i in d["applied_events"] or e.at > to:
                continue
            d["applied_events"].append(i)
            if e.kind == "close_route" and e.edge_id not in d["closed"]:
                d["closed"].append(e.edge_id)
                happened.append({"t": e.at, "type": "road_closed", "edge": e.edge_id, "note": e.note})
            elif e.kind == "open_route" and e.edge_id in d["closed"]:
                d["closed"].remove(e.edge_id)
                happened.append({"t": e.at, "type": "road_opened", "edge": e.edge_id, "note": e.note})
            elif e.kind == "new_need" and e.need:
                demo = reports.get(e.need.id) if scn.family.startswith("base") else None
                text = demo["text"] if demo else (f"New request in zone {e.need.zone}: {e.need.quantity} {e.need.unit} "
                                                  f"of {e.need.need_type}, {e.need.urgency}. {e.need.note}")
                r = self.add_report(drill_id, text, source="Incoming during drill", received_at=e.at)
                happened.append({"t": e.at, "type": "report_received", "report_id": r["id"], "note": e.note})
        d["clock"] = to
        d["event_log"] += happened
        self.store.put("drill", d, drill_id)
        self.store.decide(drill_id, drill_id, "clock_advanced", detail={"to": to, "events": happened}, actor="system")
        return {"drill": d, "events": happened}

    def set_road(self, drill_id: str, edge_id: str, open_: bool, note: str = "") -> dict:
        d = self.drill(drill_id)
        scn = self.scenario(d)
        if edge_id not in {e.id for e in scn.edges}:
            raise WorkflowError(f"Unknown road {edge_id}", 404)
        if open_ and edge_id in d["closed"]:
            d["closed"].remove(edge_id)
        elif not open_ and edge_id not in d["closed"]:
            d["closed"].append(edge_id)
        d["event_log"].append({"t": d["clock"], "type": "road_opened" if open_ else "road_closed", "edge": edge_id,
                               "note": note or "Set by officer"})
        self.store.put("drill", d, drill_id)
        self.store.decide(drill_id, edge_id, "road_opened" if open_ else "road_closed", note)
        return d

    # ------------------------------------------------------------ replay
    def _world_scenario(self, d: dict) -> Scenario:
        """The scenario as the world will play it: scheduled road events plus the officer's own road changes."""
        scn = self.scenario(d)
        events = [e for e in scn.events if e.kind != "new_need"]
        known = {(e.at, e.edge_id) for e in events}
        for ev in d["event_log"]:
            if ev["type"] in ("road_closed", "road_opened") and (ev["t"], ev["edge"]) not in known:
                events.append(ScenarioEvent(at=ev["t"], kind="close_route" if ev["type"] == "road_closed" else "open_route",
                                            edge_id=ev["edge"], note=ev.get("note", "")))
        scn.events = sorted(events, key=lambda e: e.at)
        return scn

    def simulate(self, drill_id: str, seed: int = 7) -> dict:
        d = self.drill(drill_id)
        if not d["approved_plan_id"]:
            raise WorkflowError("Approve a plan before simulating it")
        approved = self._get(d["approved_plan_id"], "plan")
        pair = self.store.get(approved["pair_id"], "plan") if approved.get("pair_id") else None
        scn = self._world_scenario(d)
        needs = [Need.model_validate(n) for n in approved["needs"]]
        runs = {}
        for label, rec in (("approved", approved), ("comparison", pair)):
            if rec is None:
                continue
            plan = Plan.model_validate(rec["plan"])
            r = simulate(scn, None, plan.policy, seed=seed, initial=plan, replan_on_events=False, needs=needs)
            runs[label] = {"plan_id": rec["id"], "policy": plan.policy, "metrics": r.metrics, "log": r.log}
        sim = {"id": new_id("sim"), "seed": seed, "noise_sigma": 0.15, "clock": d["clock"], "runs": runs,
               "world_events": [e.model_dump() for e in scn.events], "explanation": None}
        self.store.put("sim", sim, drill_id)
        self.store.decide(drill_id, sim["id"], "simulated", detail={"plan": approved["id"], "seed": seed}, actor="system")
        return sim

    def summary_for_explanation(self, sim: dict) -> dict:
        def compact(run):
            m = {k: v for k, v in run["metrics"].items() if k != "per_need"}
            m["requests"] = [{k: p[k] for k in ("need_id", "zone", "need_type", "urgency", "status", "first_arrival",
                                                "deadline")} for p in run["metrics"]["per_need"]]
            return {"policy": run["policy"], **m}
        return {label: compact(run) for label, run in sim["runs"].items()}

    def explain_sim(self, sim_id: str) -> dict:
        sim = self._get(sim_id, "sim")
        drill_id = self.store.drill_of(sim_id)
        summary = self.summary_for_explanation(sim)
        try:
            out, rec = explain(self.client(drill_id), summary)
            out |= {"model": rec.model_returned or rec.model_requested, "prompt_version": EXPLAIN_PROMPT_VERSION}
        except AgnesError as e:
            out = {"text": None, "verified": False, "shown": None, "problems": [f"Agnes unavailable: {e.detail}"],
                   "error": e.kind}
        out["raw_numbers"] = summary
        sim["explanation"] = out
        self.store.put("sim", sim, drill_id)
        return out

    def export(self, drill_id: str) -> dict:
        st = self.state(drill_id)
        st["prompt_versions"] = PROMPT_VERSIONS
        st["agnes_model"] = self.settings.agnes_model
        return st
