"""Extraction impact: how much do extraction errors change what the plan delivers?

Held-out labelled reports are grouped into batches of six (fixed order). For each batch, two
sets of needs go to the same MAVRYX planner on the base earthquake network:

* gold: the hand labels;
* extracted: claims from an extractor that an officer would be allowed to confirm (zone known,
  quote found in the report), with the officer's defaults for missing fields.

Both plans are scored against the gold needs: a gold need is met when planned units for a need
with the same zone and type cover it by the gold deadline. A planned need that earns no credit (no matching label, or too late) is uncredited.
This isolates the cost of extraction errors from planning quality; it uses planned arrivals,
not the simulator, so it is deterministic.
"""

from __future__ import annotations

from .models import NEED_UNIT, Need
from .planner import plan
from .planning import build_input
from .scenario import base_drill

# What an officer enters when a report gives no amount (same defaults in the README/user study)
OFFICER_DEFAULT_QTY = {"rescue": 1, "medical": 1, "food": 50, "water": 200}
DEADLINE = {"critical": 90, "high": 240, "medium": 480, "low": 720}
BATCH = 6


def to_needs(claims: list[dict], prefix: str) -> list[Need]:
    out = []
    for i, c in enumerate(claims):
        zone, nt = c.get("zone_id"), c.get("need_type")
        if zone not in ("A", "B", "C") or nt not in OFFICER_DEFAULT_QTY:
            continue
        if c.get("quote_found") is False:  # the officer cannot confirm an unsupported claim
            continue
        urg = c.get("urgency") or "high"
        qty = c.get("quantity") if nt in ("food", "water") and c.get("quantity") else OFFICER_DEFAULT_QTY[nt]
        out.append(Need(id=f"{prefix}-{i}", zone=zone, need_type=nt, quantity=int(qty), unit=NEED_UNIT[nt],
                        urgency=urg, deadline=DEADLINE[urg]))
    return out


def _score(gold: list[Need], used: list[Need], arrivals: dict[str, int], plan_units: dict[str, int]) -> dict:
    """Credit each gold need with units planned for a matching used need (same zone and type) that
    all arrive by the gold deadline. Units are per need type, so needs are counted, not units summed."""
    pool = {n.id: plan_units.get(n.id, 0) for n in used}
    credited = {n.id: 0 for n in used}
    met = crit_met = crit_total = 0
    share = 0.0
    for g in gold:
        got = 0
        for u in used:
            if u.zone == g.zone and u.need_type == g.need_type and pool[u.id] > 0 and arrivals.get(u.id, 10**9) <= g.deadline:
                take = min(pool[u.id], g.quantity - got)
                pool[u.id] -= take
                credited[u.id] += take
                got += take
                if got >= g.quantity:
                    break
        share += got / g.quantity
        met += int(got >= g.quantity)
        if g.urgency == "critical":
            crit_total += 1
            crit_met += int(got >= g.quantity)
    return {"gold_needs": len(gold), "gold_needs_met": met, "mean_share_met": share,
            "critical_needs": crit_total, "critical_met": crit_met,
            "uncredited_needs": sum(1 for n in used if plan_units.get(n.id, 0) > 0 and credited[n.id] == 0)}


def _plan_view(needs: list[Need]):
    scn = base_drill()
    scn.events = []
    if not needs:
        return {}, {}
    p = plan(build_input(scn, needs=needs), max_seconds=5.0)
    first, units = {}, {}
    for t in p.trips:
        for a in t.allocations:
            units[a.need_id] = units.get(a.need_id, 0) + a.quantity
            first[a.need_id] = max(first.get(a.need_id, 0), t.arrive)  # last arrival: all units there
    return first, units


def run(labelled: list[dict], extractors: dict[str, dict[str, list[dict]]]) -> dict:
    """labelled: reports with gold; extractors: name -> {report id -> claims (fields + quote_found)}."""
    held = [r for r in labelled if r.get("split") == "heldout"]
    batches = [held[i:i + BATCH] for i in range(0, len(held), BATCH)]
    totals = {name: {"gold_needs": 0, "gold_needs_met": 0, "mean_share_met": 0.0, "critical_needs": 0,
                     "critical_met": 0, "uncredited_needs": 0} for name in ["gold", *extractors]}
    for b, batch in enumerate(batches):
        gold = to_needs([{**g, "quote_found": True} for r in batch for g in r["gold"]], f"G{b}")
        sources = {"gold": gold}
        for name, preds in extractors.items():
            sources[name] = to_needs([c for r in batch for c in preds.get(r["id"], [])], f"X{b}")
        for name, used in sources.items():
            arr, units = _plan_view(used)
            s = _score(gold, used, arr, units)
            for k, v in s.items():
                totals[name][k] += v
    for t in totals.values():
        t["mean_share_met"] = round(t["mean_share_met"] / max(1, t["gold_needs"]), 3)
        t["needs_met_rate"] = round(t["gold_needs_met"] / max(1, t["gold_needs"]), 3)
        t["critical_share_met"] = round(t["critical_met"] / max(1, t["critical_needs"]), 3)
    return {"batches": len(batches), "reports": len(held), "batch_size": BATCH,
            "officer_defaults": OFFICER_DEFAULT_QTY, "results": totals}
