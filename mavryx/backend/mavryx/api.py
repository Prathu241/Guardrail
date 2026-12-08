"""HTTP API for the officer interface. The Agnes key never leaves the server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agnes import FAULT_MODES
from .config import load
from .scenario import DEV_FAMILIES, HELDOUT_FAMILIES
from .service import PROMPT_VERSIONS, Service, WorkflowError, demo_reports

STATIC = Path(__file__).parent / "static"
RESULTS = Path(__file__).resolve().parents[2] / "results"


class NewDrill(BaseModel):
    scenario: Literal["base", "earthquake", "flood", "cyclone", "variation"] = "base"
    family: str | None = None
    seed: int = 0
    preconfirmed: Literal["partial", "all", "none"] = "partial"


class AuthorReq(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class FromDraft(BaseModel):
    draft: dict | None = None


class PlanReq(BaseModel):
    reserve_vehicle: str | None = None
    reserve_until: int | None = Field(default=None, ge=0)


class NewReport(BaseModel):
    text: str = Field(max_length=4000)
    source: str = ""
    received_at: int | None = None


class ExtractReq(BaseModel):
    mode: Literal["agnes", "rules"] = "agnes"


class ManualClaim(BaseModel):
    fields: dict[str, Any]
    quote: str | None = None


class ClaimEdit(BaseModel):
    fields: dict[str, Any]


class Confirm(BaseModel):
    deadline: int | None = None
    note: str = ""


class Note(BaseModel):
    note: str = ""


class Reconcile(BaseModel):
    use_agnes: bool = True


class Resolve(BaseModel):
    action: Literal["keep_one", "both_valid", "reject_all"]
    keep_claim_id: str | None = None
    note: str = ""


class Advance(BaseModel):
    to: int


class Road(BaseModel):
    edge_id: str
    open: bool = False
    note: str = ""


class EditPlan(BaseModel):
    trips: list[dict[str, Any]]
    note: str = ""


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = ""


class Simulate(BaseModel):
    seed: int = 7


class Fault(BaseModel):
    mode: str


def create_app(service: Service | None = None) -> FastAPI:
    svc = service or Service(load())
    app = FastAPI(title="MAVRYX", version="0.1.0",
                  description="Supervised disaster-response planning drill (synthetic data; not for real dispatch)")

    @app.exception_handler(WorkflowError)
    async def _wf(_: Request, e: WorkflowError):
        return JSONResponse({"detail": str(e)}, status_code=e.status)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/meta")
    def meta():
        s = svc.settings
        return {"agnes_configured": bool(s.agnes_api_key), "agnes_model": s.agnes_model,
                "agnes_host": s.agnes_base_url.split("//")[-1].split("/")[0], "prompt_versions": PROMPT_VERSIONS,
                "fault_modes": FAULT_MODES, "fault": svc.fault, "demo_reports": demo_reports(),
                "families": {"dev": DEV_FAMILIES + ["dev-flood", "dev-cyclone"],
                             "heldout": HELDOUT_FAMILIES + ["holdout-flood-surge", "holdout-cyclone-landfall"]},
                "hazards": ["earthquake", "flood", "cyclone"], "solver_seconds": s.solver_seconds}

    @app.get("/api/drills")
    def drills():
        return [{"id": d["id"], "name": d["name"], "clock": d["clock"]} for d in svc.store.drills()]

    @app.post("/api/drills")
    def new_drill(b: NewDrill):
        d = svc.create_drill(b.scenario, b.family, b.seed, b.preconfirmed)
        return svc.state(d["id"])

    @app.get("/api/drills/{drill_id}")
    def drill(drill_id: str):
        return svc.state(drill_id)

    @app.get("/api/drills/{drill_id}/export")
    def export(drill_id: str):
        return JSONResponse(svc.export(drill_id),
                            headers={"Content-Disposition": f'attachment; filename="{drill_id}.json"'})

    @app.post("/api/drills/{drill_id}/reports")
    def add_report(drill_id: str, b: NewReport):
        return svc.add_report(drill_id, b.text, b.source, b.received_at)

    @app.post("/api/reports/{report_id}/extract")
    def extract(report_id: str, b: ExtractReq):
        return svc.extract(report_id, b.mode)

    @app.post("/api/reports/{report_id}/claims")
    def manual(report_id: str, b: ManualClaim):
        return svc.manual_claim(report_id, b.fields, b.quote)

    @app.patch("/api/claims/{claim_id}")
    def edit_claim(claim_id: str, b: ClaimEdit):
        return svc.edit_claim(claim_id, b.fields)

    @app.post("/api/claims/{claim_id}/confirm")
    def confirm(claim_id: str, b: Confirm):
        return svc.confirm_claim(claim_id, b.deadline, b.note)

    @app.post("/api/claims/{claim_id}/reject")
    def reject(claim_id: str, b: Note):
        return svc.reject_claim(claim_id, b.note)

    @app.delete("/api/drills/{drill_id}/needs/{need_id}")
    def remove_need(drill_id: str, need_id: str):
        return svc.remove_need(drill_id, need_id)

    @app.post("/api/drills/{drill_id}/reconcile")
    def reconcile(drill_id: str, b: Reconcile):
        return svc.reconcile(drill_id, b.use_agnes)

    @app.post("/api/conflicts/{conflict_id}/resolve")
    def resolve(conflict_id: str, b: Resolve):
        return svc.resolve_conflict(conflict_id, b.action, b.keep_claim_id, b.note)

    @app.post("/api/author")
    def author(b: AuthorReq):
        return svc.author_draft(b.text)

    @app.post("/api/author/{draft_id}/create")
    def from_draft(draft_id: str, b: FromDraft | None = None):
        d = svc.create_from_draft(draft_id, (b or FromDraft()).draft)
        return svc.state(d["id"])

    @app.post("/api/drills/{drill_id}/plans")
    def plans(drill_id: str, b: PlanReq | None = None):
        b = b or PlanReq()
        return svc.generate_plans(drill_id, b.reserve_vehicle, b.reserve_until)

    @app.post("/api/plans/{plan_id}/edit")
    def edit_plan(plan_id: str, b: EditPlan):
        return svc.edit_plan(plan_id, b.trips, b.note)

    @app.post("/api/plans/{plan_id}/decision")
    def decision(plan_id: str, b: Decision):
        return svc.decide_plan(plan_id, b.decision, b.note)

    @app.post("/api/drills/{drill_id}/advance")
    def advance(drill_id: str, b: Advance):
        return svc.advance(drill_id, b.to)

    @app.post("/api/drills/{drill_id}/roads")
    def road(drill_id: str, b: Road):
        return svc.set_road(drill_id, b.edge_id, b.open, b.note)

    @app.post("/api/drills/{drill_id}/simulate")
    def sim(drill_id: str, b: Simulate):
        return svc.simulate(drill_id, b.seed)

    @app.post("/api/sims/{sim_id}/explain")
    def explain(sim_id: str):
        return svc.explain_sim(sim_id)

    @app.get("/api/agnes/calls")
    def calls():
        return svc.store.calls()

    @app.post("/api/agnes/fault")
    def fault(b: Fault):
        if b.mode not in FAULT_MODES:
            raise HTTPException(400, f"mode must be one of {FAULT_MODES}")
        svc.fault = b.mode
        return {"fault": svc.fault}

    @app.get("/api/benchmark")
    def bench():
        f = RESULTS / "benchmark.json"
        if not f.is_file():
            return {"available": False, "how": "make benchmark"}
        return {"available": True, **json.loads(f.read_text())}

    if STATIC.is_dir() and (STATIC / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

        @app.get("/{path:path}")
        def spa(path: str):
            return FileResponse(STATIC / "index.html")

    return app
