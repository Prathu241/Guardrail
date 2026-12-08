"""Report extraction: Agnes proposes claims, deterministic code decides what is trusted.

Agnes output -> JSON parse -> Pydantic schema -> quote must appear in the report ->
zone must be a known zone -> units must match the need type -> missing values listed for
the officer. A claim is only a proposal; it becomes a planning need when the officer confirms it.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .agnes import AgnesClient, AgnesError, CallRecord, parse_json_object
from .models import NEED_UNIT, Scenario

EXTRACT_PROMPT_VERSION = "extract-v1"
REQUIRED_FIELDS = ("zone_id", "need_type", "quantity", "urgency")

EXTRACT_SYSTEM = """You extract disaster-relief requests from field reports written in Kannada, Hindi, English, \
or a mix (including romanised Hindi/Kannada). You output JSON only, no prose.

Return {"claims": [ ... ]} with one object per distinct request for help. Each object has exactly these keys:
  "zone_id": one of the zone IDs listed below, or null if the place is not clearly one of them
  "location_text": the place as written in the report, or null
  "need_type": "rescue" (people trapped / search and rescue), "medical" (injured / sick people needing a medical team),
               "food", or "water" (drinking water); null if unclear
  "quantity": integer amount of the resource requested, ONLY if stated in the report; otherwise null
  "unit": the unit exactly as stated for that quantity (e.g. "kits", "litres", "families", "people"), or null
  "urgency": "critical" (life at immediate risk), "high", "medium" or "low"; null if the report gives no basis
  "time_text": the time mentioned in the report, as written, or null
  "people_affected": integer number of people stated in the report, or null
  "quote": the exact words from the report that support this claim, copied character for character
  "quote_english": an English translation of the quote
  "uncertain": list of the keys above whose value you are not sure about

Rules: never invent a value; use null when the report does not state it. Do not convert units \
(40 families is not 40 kits). The quote must be an exact substring of the report."""


class AgnesClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")
    zone_id: str | None = None
    location_text: str | None = None
    need_type: Literal["rescue", "medical", "food", "water"] | None = None
    quantity: int | None = Field(default=None, ge=0)
    unit: str | None = None
    urgency: Literal["critical", "high", "medium", "low"] | None = None
    time_text: str | None = None
    people_affected: int | None = Field(default=None, ge=0)
    quote: str = Field(min_length=1)
    quote_english: str | None = None
    uncertain: list[str] = Field(default_factory=list)

    @field_validator("quantity", "people_affected", mode="before")
    @classmethod
    def _intish(cls, v):
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v


class AgnesExtraction(BaseModel):
    model_config = ConfigDict(extra="ignore")
    claims: list[AgnesClaim]


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFC", s)
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return re.sub(r"\s+", " ", s).strip().casefold()


def quote_in_report(quote: str, report: str) -> bool:
    q = normalize(quote).strip(" .,'\"")
    return bool(q) and q in normalize(report)


_UNIT_ALIASES = {
    "kits": {"kit", "kits", "food kits", "food kit", "packets", "ಕಿಟ್", "ಕಿಟ್‌ಗಳು", "किट"},
    "litres": {"l", "litre", "litres", "liter", "liters", "ltr", "ಲೀಟರ್", "लीटर"},
    "crews": {"crew", "crews", "rescue teams", "teams"},
    "teams": {"team", "teams", "medical team", "medical teams"},
}


def unit_ok(need_type: str | None, unit: str | None) -> bool:
    if need_type is None or unit is None:
        return False
    return normalize(unit) in _UNIT_ALIASES[NEED_UNIT[need_type]]


def match_zone(scn: Scenario, text: str | None) -> str | None:
    if not text:
        return None
    t = normalize(text)
    hits = {z.id for z in scn.zones() for a in [z.name, *z.aliases] if normalize(a) and normalize(a) in t}
    return hits.pop() if len(hits) == 1 else None


def review_claim(scn: Scenario, report_text: str, c: AgnesClaim) -> dict:
    """Deterministic checks on one proposed claim. Returns the claim record for the officer queue."""
    flags: list[str] = []
    zones = {z.id for z in scn.zones()}
    zone_id = c.zone_id
    if zone_id is not None and zone_id not in zones:
        flags.append(f"Zone '{zone_id}' is not a zone in this drill")
        zone_id = None
    alias_zone = match_zone(scn, c.location_text) or match_zone(scn, c.quote)
    if zone_id and alias_zone and alias_zone != zone_id:
        flags.append(f"Location text suggests zone {alias_zone}, Agnes said {zone_id}")
    quote_ok = quote_in_report(c.quote, report_text)
    if not quote_ok:
        flags.append("Quote not found in the report: claim cannot be used until corrected")
    quantity = c.quantity
    if quantity is not None and not unit_ok(c.need_type, c.unit):
        flags.append(f"Quantity {quantity} {c.unit or '(no unit)'} is not in {NEED_UNIT.get(c.need_type or '', 'a planning unit')}: "
                     "officer must set the amount")
        quantity = None
    if c.need_type in ("rescue", "medical") and c.quantity is None and c.people_affected:
        flags.append(f"{c.people_affected} people stated; officer must decide how many teams to send")
    for u in c.uncertain:
        flags.append(f"Agnes marked '{u}' as uncertain")
    fields = {"zone_id": zone_id, "need_type": c.need_type, "quantity": quantity, "urgency": c.urgency,
              "unit": NEED_UNIT[c.need_type] if c.need_type else None, "location_text": c.location_text,
              "time_text": c.time_text, "people_affected": c.people_affected}
    missing = [f for f in REQUIRED_FIELDS if fields[f] is None]
    return {"fields": fields, "quote": c.quote, "quote_english": c.quote_english, "quote_found": quote_ok,
            "missing": missing, "flags": flags, "raw": c.model_dump()}


def extract_with_agnes(client: AgnesClient, scn: Scenario, report_text: str) -> tuple[list[dict], CallRecord]:
    zones = "\n".join(f"  {z.id}: {z.name} (also called: {', '.join(z.aliases) or '-'})" for z in scn.zones())
    msgs = [{"role": "system", "content": EXTRACT_SYSTEM + "\n\nZones in this drill:\n" + zones},
            {"role": "user", "content": f"Report:\n<<<\n{report_text}\n>>>"}]
    text, rec = client.chat("extract", EXTRACT_PROMPT_VERSION, msgs)
    try:
        parsed = AgnesExtraction.model_validate(parse_json_object(text))
    except (ValueError, ValidationError) as e:
        rec.status, rec.error = "error", f"Invalid structured output: {str(e)[:300]}"
        raise AgnesError("schema", rec.error, rec) from e
    return [review_claim(scn, report_text, c) for c in parsed.claims], rec


# ---------------------------------------------------------------- rule-based baseline

_DIGITS = str.maketrans("०१२३४५६७८९೦೧೨೩೪೫೬೭೮೯", "01234567890123456789")
_KEYWORDS = {
    "rescue": ["trapped", "stuck", "collapsed", "debris", "rubble", "fas", "phas", "dabe", "dab gaye", "मलबे", "फंसे",
               "फँसे", "ಸಿಲುಕಿ", "ಕುಸಿದ", "ಅವಶೇಷ"],
    "medical": ["injured", "doctor", "medical", "bleeding", "ghayal", "ghayal", "घायल", "डॉक्टर", "ಗಾಯ", "ವೈದ್ಯ"],
    "food": ["food", "khana", "khaana", "ration", "kits", "खाना", "भोजन", "राशन", "ಆಹಾರ", "ಊಟ"],
    "water": ["water", "paani", "pani", "पानी", "ನೀರು", "ನೀರಿನ"],
}
_URGENT = ["urgent", "immediately", "critical", "turant", "jaldi", "तुरंत", "जल्दी", "ತುರ್ತು", "ತಕ್ಷಣ"]


def extract_with_rules(scn: Scenario, report_text: str) -> list[dict]:
    """Keyword-and-regex baseline used for comparison (and offered as a labelled draft offline)."""
    text = report_text.translate(_DIGITS)
    sentences = [s for s in re.split(r"(?<=[.!?।])\s+|\n+", text) if s.strip()]
    low = normalize(text)
    zone = match_zone(scn, text)
    urgent = any(normalize(k) in low for k in _URGENT)
    out = []
    for nt, kws in _KEYWORDS.items():
        hit = next((s for s in sentences if any(normalize(k) in normalize(s) for k in kws)), None)
        if not hit:
            continue
        qty = None
        unit_re = {"food": r"(\d+)\s*(kits?|किट|ಕಿಟ್)", "water": r"(\d+)\s*(litres?|liters?|ltr|l\b|लीटर|ಲೀಟರ್)"}.get(nt)
        if unit_re:
            m = re.search(unit_re, hit, re.I)
            qty = int(m.group(1)) if m else None
        ppl = re.search(r"(\d+)\s*(people|log|लोग|ಜನ)", hit, re.I)
        urg = "critical" if nt in ("rescue", "medical") else ("high" if urgent else None)
        c = AgnesClaim(zone_id=zone, location_text=None, need_type=nt, quantity=qty,
                       unit=NEED_UNIT[nt] if qty is not None else None, urgency=urg,
                       people_affected=int(ppl.group(1)) if ppl else None, quote=hit.strip())
        rec = review_claim(scn, report_text, c)
        # the quote was taken from digit-normalised text; check it against that text
        rec["quote_found"] = quote_in_report(hit, text)
        rec["flags"] = [f for f in rec["flags"] if not f.startswith("Quote not found")] if rec["quote_found"] else rec["flags"]
        out.append(rec)
    return out


# ---------------------------------------------------------------- scoring against hand labels

SCORED_FIELDS = ("zone_id", "need_type", "quantity", "urgency", "people_affected")


def score(predicted: list[list[dict]], gold: list[list[dict]], texts: list[str]) -> dict:
    """Field-level precision/recall/F1. Predicted claims are paired with gold claims by (zone, need type)."""
    tp = fp = fn = 0
    per_field = {f: {"tp": 0, "fp": 0, "fn": 0} for f in SCORED_FIELDS}
    unsupported = total_pred = 0
    for preds, golds, _text in zip(predicted, gold, texts, strict=True):
        unmatched = list(golds)
        for p in preds:
            total_pred += 1
            f = p["fields"]
            g = next((g for g in unmatched if g["need_type"] == f["need_type"]
                      and (g.get("zone_id") == f["zone_id"] or f["zone_id"] is None)), None)
            if not p.get("quote_found") or g is None:
                unsupported += 1
            if g is not None:
                unmatched.remove(g)
            for fld in SCORED_FIELDS:
                pv, gv = f.get(fld), (g or {}).get(fld)
                if pv is not None and gv is not None and pv == gv:
                    per_field[fld]["tp"] += 1
                elif pv is not None:
                    per_field[fld]["fp"] += 1
                    if gv is not None:
                        per_field[fld]["fn"] += 1
                elif gv is not None:
                    per_field[fld]["fn"] += 1
        for g in unmatched:
            for fld in SCORED_FIELDS:
                if g.get(fld) is not None:
                    per_field[fld]["fn"] += 1
    out = {}
    for fld, c in per_field.items():
        tp, fp, fn = c["tp"], c["fp"], c["fn"]
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        out[fld] = {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
                    **c}
    tps = sum(c["tp"] for c in per_field.values())
    fps = sum(c["fp"] for c in per_field.values())
    fns = sum(c["fn"] for c in per_field.values())
    P = tps / (tps + fps) if tps + fps else 0.0
    R = tps / (tps + fns) if tps + fns else 0.0
    return {"micro_f1": round(2 * P * R / (P + R), 3) if P + R else 0.0, "micro_precision": round(P, 3),
            "micro_recall": round(R, 3), "unsupported_claim_rate": round(unsupported / total_pred, 3) if total_pred else 0.0,
            "predicted_claims": total_pred, "fields": out}
