"""Agnes drill authoring: schema, range checks, quote checks, officer creates the drill."""

import dataclasses
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from mavryx.api import create_app
from mavryx.authoring import AuthoredDrill, build, parse
from mavryx.config import load
from mavryx.service import Service
from mavryx.store import Store

TEXT = ("Cyclone exercise. 2 rescue crews, 1 medical team, one truck and one jeep, 100 food kits and 800 litres of water. "
        "Evacuate the fishing hamlet before landfall, critical, within 80 minutes. Landfall from minute 100 to 180.")
DRAFT = {"hazard": "cyclone", "title": "Hamlet evacuation", "rescue_crews": 2, "medical_teams": 1, "trucks": 1,
         "small_vehicles": 1, "boats": 0, "food_kits": 100, "water_litres": 800,
         "needs": [{"zone": "A", "need_type": "rescue", "quantity": 2, "urgency": "critical", "deadline_min": 80,
                    "created_at": 0, "note": "", "quote": "Evacuate the fishing hamlet before landfall"}],
         "closures": [{"edge_id": "E2", "at": 180, "note": "trees down"}], "halt": {"start": 100, "end": 180}}


def server(replies):
    it = iter(replies)

    def handler(request):
        return httpx.Response(200, json={"model": "agnes-test", "choices": [{"message": {"content": next(it)}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    return handler


def client(replies):
    s = dataclasses.replace(load(), agnes_api_key="k", solver_seconds=5)
    return TestClient(create_app(Service(s, Store(":memory:"), transport=httpx.MockTransport(server(replies)))))


def test_schema_rejects_out_of_range_and_wrong_hazard_parts():
    assert parse(json.dumps(DRAFT)).hazard == "cyclone"
    bad = json.loads(json.dumps(DRAFT))
    bad["needs"][0]["quantity"] = 40  # 40 rescue crews
    with pytest.raises(ValueError, match="rescue quantity"):
        parse(json.dumps(bad))
    bad = json.loads(json.dumps(DRAFT))
    bad["boats"] = 2  # boats outside the flood network
    with pytest.raises(ValueError, match="boats"):
        parse(json.dumps(bad))
    bad = json.loads(json.dumps(DRAFT))
    bad["halt"] = {"start": 100, "end": 110}
    with pytest.raises(ValueError, match="30-240"):
        parse(json.dumps(bad))


def test_build_uses_template_network_and_draft_resources():
    scn = build(AuthoredDrill.model_validate(DRAFT))
    assert [h.start for h in scn.halts] == [100] and len(scn.vehicles) == 2 and len(scn.teams) == 3
    assert any(e.kind == "close_route" and e.edge_id == "E2" for e in scn.events)


def test_author_then_officer_creates_drill():
    api = client([json.dumps(DRAFT)])
    r = api.post("/api/author", json={"text": TEXT}).json()
    assert r["draft"]["hazard"] == "cyclone" and r["issues"] == [] and r["error"] is None
    st = api.post(f"/api/author/{r['id']}/create").json()
    assert st["drill"]["hazard"] == "cyclone" and len(st["drill"]["needs"]) == 1
    plans = api.post(f"/api/drills/{st['drill']['id']}/plans").json()
    assert plans["mavryx"]["check"]["ok"]
    calls = api.get("/api/agnes/calls").json()
    assert any(c["task"] == "author" and c["prompt_version"] == "author-v1" for c in calls)


def test_unknown_road_blocks_and_bad_quote_is_flagged():
    d = json.loads(json.dumps(DRAFT))
    d["closures"][0]["edge_id"] = "E99"
    d["needs"][0]["quote"] = "something the officer never wrote"
    api = client([json.dumps(d)])
    r = api.post("/api/author", json={"text": TEXT}).json()
    assert any(i.startswith("BLOCK") for i in r["issues"]) and any("quote" in i for i in r["issues"])
    assert api.post(f"/api/author/{r['id']}/create").status_code == 400
    d["closures"] = []  # officer fixes the draft
    assert api.post(f"/api/author/{r['id']}/create", json={"draft": d}).status_code == 200


def test_invalid_reply_is_repaired_once_then_fails_cleanly():
    api = client(["not json", '{"hazard": "volcano"}'])
    r = api.post("/api/author", json={"text": TEXT}).json()
    assert r["draft"] is None and r["error"]["kind"] == "schema"
    assert api.post(f"/api/author/{r['id']}/create").status_code == 400
