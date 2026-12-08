"""Duplicate and conflict detection across reports.

A deterministic pass always runs. Agnes can add proposals (e.g. the same incident described
in two languages); each proposal is checked: the claim IDs must exist, come from different
reports, and refer to the same zone and need type. Conflicts stay open until the officer
resolves them, and claims in an open conflict cannot be confirmed.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .agnes import AgnesClient, AgnesError, CallRecord, parse_json_object

RECONCILE_PROMPT_VERSION = "reconcile-v1"

RECONCILE_SYSTEM = """You compare structured claims extracted from disaster field reports. Find pairs that describe \
the same incident (duplicates) and pairs that describe the same incident but disagree on a value (conflicts). \
Output JSON only: {"links": [{"claim_ids": ["<id>", "<id>"], "kind": "duplicate" | "conflict", \
"reason": "<one sentence>"}]}. Only link claims from different reports. If nothing matches, return {"links": []}."""


class Link(BaseModel):
    model_config = ConfigDict(extra="ignore")
    claim_ids: list[str] = Field(min_length=2, max_length=2)
    kind: Literal["duplicate", "conflict"]
    reason: str


class Links(BaseModel):
    model_config = ConfigDict(extra="ignore")
    links: list[Link]


def deterministic(claims: list[dict]) -> list[dict]:
    """claims: {id, report_id, fields} records that are pending or confirmed."""
    out = []
    for i, a in enumerate(claims):
        for b in claims[i + 1:]:
            fa, fb = a["fields"], b["fields"]
            if a["report_id"] == b["report_id"] or not fa.get("zone_id") or fa.get("zone_id") != fb.get("zone_id"):
                continue
            if not fa.get("need_type") or fa.get("need_type") != fb.get("need_type"):
                continue
            diffs = []
            qa, qb = fa.get("quantity"), fb.get("quantity")
            if qa is not None and qb is not None and abs(qa - qb) > 0.2 * max(qa, qb):
                diffs.append(f"quantity {qa} vs {qb}")
            pa, pb = fa.get("people_affected"), fb.get("people_affected")
            if pa is not None and pb is not None and pa != pb:
                diffs.append(f"people {pa} vs {pb}")
            if fa.get("urgency") and fb.get("urgency") and fa["urgency"] != fb["urgency"]:
                diffs.append(f"urgency {fa['urgency']} vs {fb['urgency']}")
            kind = "conflict" if diffs else "duplicate"
            reason = (f"Same zone {fa['zone_id']} and need ({fa['need_type']}) but " + ", ".join(diffs)) if diffs else \
                f"Same zone {fa['zone_id']} and need ({fa['need_type']}) reported twice"
            out.append({"claim_ids": [a["id"], b["id"]], "kind": kind, "reason": reason, "source": "rules"})
    return out


def with_agnes(client: AgnesClient, claims: list[dict]) -> tuple[list[dict], CallRecord]:
    payload = [{"id": c["id"], "report_id": c["report_id"], **{k: c["fields"].get(k) for k in
                ("zone_id", "need_type", "quantity", "unit", "urgency", "people_affected", "time_text")},
                "quote": c.get("quote")} for c in claims]
    msgs = [{"role": "system", "content": RECONCILE_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
    text, rec = client.chat("reconcile", RECONCILE_PROMPT_VERSION, msgs, max_tokens=1200)
    try:
        links = Links.model_validate(parse_json_object(text)).links
    except (ValueError, ValidationError) as e:
        rec.status, rec.error = "error", f"Invalid structured output: {str(e)[:300]}"
        raise AgnesError("schema", rec.error, rec) from e
    by_id = {c["id"]: c for c in claims}
    out = []
    for lk in links:
        a, b = (by_id.get(i) for i in lk.claim_ids)
        if a is None or b is None:
            continue  # unknown ID: dropped
        if a["report_id"] == b["report_id"]:
            continue
        if a["fields"].get("zone_id") != b["fields"].get("zone_id") or a["fields"].get("need_type") != b["fields"].get("need_type"):
            # Agnes may still be right (e.g. a mis-mapped zone): keep it, but as a conflict for the officer
            out.append({"claim_ids": lk.claim_ids, "kind": "conflict", "source": "agnes",
                        "reason": f"Agnes: {lk.reason} (zone or need type differ: officer must check)"})
            continue
        out.append({"claim_ids": lk.claim_ids, "kind": lk.kind, "reason": f"Agnes: {lk.reason}", "source": "agnes"})
    return out, rec


def merge(*groups: list[dict]) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for g in groups:
        for link in g:
            key = tuple(sorted(link["claim_ids"]))
            if key not in seen or (link["kind"] == "conflict" and seen[key]["kind"] != "conflict"):
                seen[key] = link
    return list(seen.values())
