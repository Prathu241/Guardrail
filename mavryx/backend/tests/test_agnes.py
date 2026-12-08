"""Agnes client, extraction checks, reconciliation and explanation checks (no network)."""

import dataclasses
import json

import httpx
import pytest

from mavryx.agnes import AgnesClient, AgnesError, parse_json_object
from mavryx.config import load
from mavryx.explain import check_numbers, explain, facts_from
from mavryx.extraction import extract_with_agnes, quote_in_report, unit_ok
from mavryx.reconcile import deterministic, with_agnes
from mavryx.scenario import base_drill

REPORT = "शिवाजी नगर में इमारत गिरी है, मलबे में 5 लोग फंसे हैं। हालत गंभीर है, तुरंत बचाव दल भेजें।"


def settings(**kw):
    return dataclasses.replace(load(), agnes_api_key="test-key", agnes_model="agnes-test", agnes_max_retries=3, **kw)


def reply(content, status=200, model="agnes-test-0901"):
    return httpx.Response(status, json={"model": model, "choices": [{"message": {"content": content}}],
                                        "usage": {"prompt_tokens": 100, "completion_tokens": 50}})


class Script:
    """A scripted Agnes server."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request):
        self.requests.append(json.loads(request.content))
        r = self.responses.pop(0)
        return r if isinstance(r, httpx.Response) else reply(r)


def client(script, calls=None, **kw):
    return AgnesClient(settings(**kw), transport=httpx.MockTransport(script),
                       on_call=(calls.append if calls is not None else None), sleep=lambda s: None)


GOOD = json.dumps({"claims": [{"zone_id": "A", "location_text": "शिवाजी नगर", "need_type": "rescue", "quantity": None,
                               "unit": None, "urgency": "critical", "people_affected": 5,
                               "quote": "मलबे में 5 लोग फंसे हैं", "quote_english": "5 people trapped in the debris",
                               "uncertain": []}]}, ensure_ascii=False)


def test_extraction_happy_path_records_model_and_prompt():
    calls = []
    s = Script(GOOD)
    claims, rec = extract_with_agnes(client(s, calls), base_drill(), REPORT)
    assert len(claims) == 1
    c = claims[0]
    assert c["quote_found"] and c["fields"]["zone_id"] == "A" and c["missing"] == ["quantity"]
    assert any("officer must decide" in f for f in c["flags"])
    assert rec.model_returned == "agnes-test-0901" and rec.prompt_version == "extract-v1"
    assert calls[0].tokens_in == 100
    assert s.requests[0]["model"] == "agnes-test" and s.requests[0]["temperature"] == 0


def test_retries_429_and_503_then_succeeds():
    s = Script(httpx.Response(429, headers={"retry-after": "0"}), httpx.Response(503), GOOD)
    calls = []
    claims, rec = extract_with_agnes(client(s, calls), base_drill(), REPORT)
    assert rec.retries == 2 and claims


def test_gives_up_after_bounded_retries():
    s = Script(*[httpx.Response(503)] * 4)
    calls = []
    with pytest.raises(AgnesError) as e:
        extract_with_agnes(client(s, calls), base_drill(), REPORT)
    assert e.value.kind == "http" and calls[0].retries == 3 and calls[0].status == "error"
    assert len(s.requests) == 4


def test_no_retry_on_400():
    s = Script(httpx.Response(400, text="bad request"))
    with pytest.raises(AgnesError):
        extract_with_agnes(client(s), base_drill(), REPORT)
    assert len(s.requests) == 1


def test_malformed_json_is_rejected_after_one_repair():
    calls = []
    s = Script('{"claims": [{"zone_id": ', '{"claims": [')
    with pytest.raises(AgnesError) as e:
        extract_with_agnes(client(s, calls), base_drill(), REPORT)
    assert e.value.kind == "schema"
    assert [c.status for c in calls] == ["error", "error"]  # validation failures are logged as errors
    assert [c.prompt_version for c in calls] == ["extract-v1", "extract-v1+repair"]
    assert len(s.requests) == 2


def test_repair_recovers_from_one_bad_reply():
    calls = []
    s = Script('{"claims": [{"zone_id": ', GOOD)
    claims, rec = extract_with_agnes(client(s, calls), base_drill(), REPORT)
    assert claims and rec.prompt_version == "extract-v1+repair"
    assert s.requests[0]["response_format"] == {"type": "json_object"}
    assert s.requests[1]["messages"][-2]["role"] == "assistant"  # the bad reply is shown back once


def test_schema_violation_is_rejected():
    bad = json.dumps({"claims": [{"zone_id": "A", "need_type": "helicopter", "quote": "x"}]})
    with pytest.raises(AgnesError) as e:
        extract_with_agnes(client(Script(bad, bad)), base_drill(), REPORT)
    assert e.value.kind == "schema"


def test_invented_quote_and_unknown_zone_are_flagged():
    fake = json.dumps({"claims": [{"zone_id": "Z", "need_type": "water", "quantity": 900, "unit": "litres",
                                   "urgency": "critical", "quote": "900 litres of water needed urgently"}]})
    claims, _ = extract_with_agnes(client(Script(fake)), base_drill(), REPORT)
    c = claims[0]
    assert not c["quote_found"] and c["fields"]["zone_id"] is None and "zone_id" in c["missing"]


def test_families_are_not_kits():
    data = json.dumps({"claims": [{"zone_id": "C", "need_type": "water", "quantity": 40, "unit": "families",
                                   "urgency": "medium", "quote": "40 families have no drinking water"}]})
    text = "Hill Colony residents say 40 families have no drinking water since last night."
    claims, _ = extract_with_agnes(client(Script(data)), base_drill(), text)
    assert claims[0]["fields"]["quantity"] is None and "quantity" in claims[0]["missing"]


def test_not_configured():
    c = AgnesClient(dataclasses.replace(load(), agnes_api_key=None))
    with pytest.raises(AgnesError) as e:
        c.chat("extract", "v", [])
    assert e.value.kind == "not_configured"


def test_injected_faults():
    c = AgnesClient(settings(), sleep=lambda s: None)
    c.set_fault("http_503")
    with pytest.raises(AgnesError):
        c.chat("extract", "v", [])
    c.set_fault("malformed_json")
    with pytest.raises(AgnesError):
        extract_with_agnes(c, base_drill(), REPORT)


def test_quote_matching_and_units():
    assert quote_in_report("  मलबे में 5   लोग फंसे हैं ", REPORT)
    assert not quote_in_report("12 लोग फंसे हैं", REPORT)
    assert unit_ok("food", "Kits") and unit_ok("water", "L") and not unit_ok("water", "families")


def test_parse_json_with_fences():
    assert parse_json_object('Here:\n```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json_object("no json")


def test_reconcile_conflict_and_agnes_validation():
    claims = [
        {"id": "c1", "report_id": "r1", "quote": "12", "fields": {"zone_id": "A", "need_type": "rescue", "people_affected": 12,
                                                                  "urgency": "critical"}},
        {"id": "c2", "report_id": "r2", "quote": "5", "fields": {"zone_id": "A", "need_type": "rescue", "people_affected": 5,
                                                                 "urgency": "critical"}},
        {"id": "c3", "report_id": "r3", "quote": "w", "fields": {"zone_id": "C", "need_type": "water"}},
    ]
    links = deterministic(claims)
    assert links == [{"claim_ids": ["c1", "c2"], "kind": "conflict", "source": "rules",
                      "reason": "Same zone A and need (rescue) but people 12 vs 5"}]
    reply_links = json.dumps({"links": [{"claim_ids": ["c1", "c9"], "kind": "duplicate", "reason": "x"},
                                        {"claim_ids": ["c1", "c3"], "kind": "duplicate", "reason": "same"}]})
    out, _ = with_agnes(client(Script(reply_links)), claims)
    assert len(out) == 1 and out[0]["kind"] == "conflict"  # unknown id dropped; mismatched pair kept for the officer


def test_explanation_numbers_are_checked():
    summary = {"approved": {"fulfilled_on_time": 4, "mean_wait_critical_min": 39.0, "unmet_water_litres": 0}}
    facts = facts_from(summary)
    assert check_numbers("MAVRYX met 4 requests on time; critical help waited 39 minutes.", facts) == []
    assert check_numbers("MAVRYX met 5 requests on time.", facts)
    assert check_numbers("Critical help waited 4 minutes.", facts)  # right number, wrong unit
    out, _ = explain(client(Script("It met 4 requests on time and saved 30 minutes.")), summary)
    assert not out["verified"] and out["shown"] is None
