"""The officer workflow through the HTTP API."""

import dataclasses
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from mavryx.api import create_app
from mavryx.config import load
from mavryx.service import Service
from mavryx.store import Store

KN = "ಶಿವಾಜಿ ನಗರದಲ್ಲಿ ಕಟ್ಟಡ ಕುಸಿದಿದೆ. ಸುಮಾರು 12 ಜನ ಅವಶೇಷಗಳಡಿ ಸಿಲುಕಿದ್ದಾರೆ. ತುರ್ತಾಗಿ ವೈದ್ಯರ ತಂಡ ಬೇಕು."
HI = "शिवाजी नगर में इमारत गिरी है, मलबे में 5 लोग फंसे हैं। तुरंत बचाव दल भेजें।"


def agnes_server(request):
    body = json.loads(request.content)
    task_prompt = body["messages"][0]["content"]
    user = body["messages"][-1]["content"]
    if "extract" in task_prompt.lower() and "Report:" in user:
        if "ಶಿವಾಜಿ" in user:
            claims = [{"zone_id": "A", "need_type": "rescue", "urgency": "critical", "people_affected": 12,
                       "quote": "ಸುಮಾರು 12 ಜನ ಅವಶೇಷಗಳಡಿ ಸಿಲುಕಿದ್ದಾರೆ", "quote_english": "About 12 people are trapped"},
                      {"zone_id": "A", "need_type": "medical", "urgency": "critical",
                       "quote": "ತುರ್ತಾಗಿ ವೈದ್ಯರ ತಂಡ ಬೇಕು", "quote_english": "A doctors' team is needed urgently"}]
        else:
            claims = [{"zone_id": "A", "need_type": "rescue", "urgency": "critical", "people_affected": 5,
                       "quote": "मलबे में 5 लोग फंसे हैं"}]
        content = json.dumps({"claims": claims}, ensure_ascii=False)
    elif "compare structured claims" in task_prompt:
        content = json.dumps({"links": []})
    else:
        content = "MAVRYX met 4 requests on time."
    return httpx.Response(200, json={"model": "agnes-test", "choices": [{"message": {"content": content}}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


@pytest.fixture
def api():
    s = dataclasses.replace(load(), agnes_api_key="k", solver_seconds=5)
    svc = Service(s, Store(":memory:"), transport=httpx.MockTransport(agnes_server))
    return TestClient(create_app(svc))


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def test_full_drill(api):
    st = ok(api.post("/api/drills", json={}))
    did = st["drill"]["id"]
    assert [n["id"] for n in st["drill"]["needs"]] == ["N-B1", "N-C1"]

    r1 = ok(api.post(f"/api/drills/{did}/reports", json={"text": KN, "source": "call"}))
    ex = ok(api.post(f"/api/reports/{r1['id']}/extract", json={"mode": "agnes"}))
    rescue, medical = ex["claims"]
    assert rescue["quote_found"] and rescue["missing"] == ["quantity"]

    # cannot confirm with a missing quantity
    assert api.post(f"/api/claims/{rescue['id']}/confirm", json={}).status_code == 400
    ok(api.patch(f"/api/claims/{rescue['id']}", json={"fields": {"quantity": 2}}))
    ok(api.patch(f"/api/claims/{medical['id']}", json={"fields": {"quantity": 1}}))

    # a second report disagrees on the headcount -> conflict blocks confirmation
    r2 = ok(api.post(f"/api/drills/{did}/reports", json={"text": HI}))
    other = ok(api.post(f"/api/reports/{r2['id']}/extract", json={}))["claims"][0]
    rec = ok(api.post(f"/api/drills/{did}/reconcile", json={"use_agnes": True}))
    conflict = next(c for c in rec["created"] if set(c["claim_ids"]) == {rescue["id"], other["id"]})
    assert conflict["kind"] == "conflict"
    assert api.post(f"/api/claims/{rescue['id']}/confirm", json={}).status_code == 400
    ok(api.post(f"/api/conflicts/{conflict['id']}/resolve", json={"action": "keep_one", "keep_claim_id": rescue["id"]}))
    ok(api.post(f"/api/claims/{rescue['id']}/confirm", json={}))
    ok(api.post(f"/api/claims/{medical['id']}/confirm", json={}))

    plans = ok(api.post(f"/api/drills/{did}/plans"))
    m, b = plans["mavryx"], plans["urgency_first"]
    assert m["check"]["ok"] and b["check"]["ok"]
    assert all(o["status"] == "covered" for o in m["plan"]["outcomes"])

    # an officer edit that double-books the truck is caught and cannot be approved
    trips = [t for t in m["plan"]["trips"]]
    clash = dict(trips[0])
    clash["id"] = "clash"
    edited = ok(api.post(f"/api/plans/{m['id']}/edit", json={"trips": trips + [clash], "note": "test"}))
    assert not edited["check"]["ok"]
    assert api.post(f"/api/plans/{edited['id']}/decision", json={"decision": "approve"}).status_code == 400

    ok(api.post(f"/api/plans/{m['id']}/decision", json={"decision": "approve", "note": "looks right"}))
    adv = ok(api.post(f"/api/drills/{did}/advance", json={"to": 60}))
    assert {e["type"] for e in adv["events"]} == {"road_closed", "report_received"}
    # old plan was made at T+0: approving anything stale is refused, replanning keeps departed trips
    replan = ok(api.post(f"/api/drills/{did}/plans"))
    assert any(t["frozen"] for t in replan["mavryx"]["plan"]["trips"])
    assert replan["mavryx"]["check"]["ok"]
    ok(api.post(f"/api/plans/{replan['mavryx']['id']}/decision", json={"decision": "approve"}))

    sim = ok(api.post(f"/api/drills/{did}/simulate", json={"seed": 7}))
    assert set(sim["runs"]) == {"approved", "comparison"}
    exp = ok(api.post(f"/api/sims/{sim['id']}/explain"))
    assert "verified" in exp

    state = ok(api.get(f"/api/drills/{did}"))
    actions = [d["action"] for d in state["decisions"]]
    assert "claim_confirmed" in actions and "plan_approved" in actions
    assert all(c["model_returned"] == "agnes-test" for c in state["agnes_calls"] if c["status"] == "ok")
    ok(api.get(f"/api/drills/{did}/export"))


def test_agnes_failure_falls_back_to_manual_entry(api):
    did = ok(api.post("/api/drills", json={}))["drill"]["id"]
    rep = ok(api.post(f"/api/drills/{did}/reports", json={"text": KN}))
    ok(api.post("/api/agnes/fault", json={"mode": "http_503"}))
    ex = ok(api.post(f"/api/reports/{rep['id']}/extract", json={"mode": "agnes"}))
    assert ex["error"]["kind"] == "http" and ex["claims"] == []
    calls = ok(api.get(f"/api/drills/{did}"))["agnes_calls"]
    assert calls[-1]["retries"] == 3 and calls[-1]["fault"] == "http_503"
    ok(api.post("/api/agnes/fault", json={"mode": "none"}))
    c = ok(api.post(f"/api/reports/{rep['id']}/claims", json={
        "fields": {"zone_id": "A", "need_type": "rescue", "quantity": 2, "urgency": "critical"},
        "quote": "ಸುಮಾರು 12 ಜನ ಅವಶೇಷಗಳಡಿ ಸಿಲುಕಿದ್ದಾರೆ"}))
    assert c["source"] == "manual" and c["quote_found"]
    ok(api.post(f"/api/claims/{c['id']}/confirm", json={}))


def test_bad_quote_claim_cannot_be_confirmed(api):
    did = ok(api.post("/api/drills", json={}))["drill"]["id"]
    rep = ok(api.post(f"/api/drills/{did}/reports", json={"text": KN}))
    ok(api.post("/api/agnes/fault", json={"mode": "bad_quote"}))
    c = ok(api.post(f"/api/reports/{rep['id']}/extract", json={}))["claims"][0]
    assert not c["quote_found"]
    r = api.post(f"/api/claims/{c['id']}/confirm", json={})
    assert r.status_code == 400 and "quote" in r.json()["detail"]


def test_input_validation(api):
    did = ok(api.post("/api/drills", json={}))["drill"]["id"]
    assert api.post(f"/api/drills/{did}/reports", json={"text": "   "}).status_code == 400
    rep = ok(api.post(f"/api/drills/{did}/reports", json={"text": "x"}))
    assert api.post(f"/api/reports/{rep['id']}/claims", json={"fields": {"zone_id": "Q"}}).status_code == 400
    assert api.post(f"/api/reports/{rep['id']}/claims", json={"fields": {"quantity": -3}}).status_code == 400
    assert api.post(f"/api/drills/{did}/advance", json={"to": 5000}).status_code == 400
    assert api.get("/api/drills/nope").status_code == 404
    assert api.post(f"/api/drills/{did}/simulate", json={}).status_code == 400
