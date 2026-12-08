"""Plan explanation: Agnes drafts, a deterministic check verifies every number and unit.

The explanation is drafted from saved simulation results only. Every number in the text
must equal a number in those results with a compatible unit; otherwise the explanation is
withheld and the raw numbers are shown instead.
"""

from __future__ import annotations

import json
import re

from .agnes import AgnesClient, CallRecord

EXPLAIN_PROMPT_VERSION = "explain-v1"

EXPLAIN_SYSTEM = """You explain a disaster-response drill result to an operations officer in plain English. \
Use only the numbers in the JSON you are given; do not compute new numbers (no differences, sums or percentages \
that are not in the JSON). Mention which plan met more requests on time, the waiting time for critical requests, \
and any unmet requests with their reason. At most 120 words. Plain text, no markdown. \
Write units after numbers: "minutes", "kits", "litres", "requests"."""

_UNIT_CLASSES = {
    "minutes": {"min", "mins", "minute", "minutes"},
    "kits": {"kit", "kits"},
    "litres": {"l", "litre", "litres", "liter", "liters"},
    "ms": {"ms", "milliseconds"},
    "percent": {"%", "percent"},
    "count": {"request", "requests", "need", "needs", "crew", "crews", "team", "teams", "trip", "trips", "seed", "seeds",
              "vehicle", "vehicles", "of"},
}
_NUM = re.compile(r"(?<![\w\-+.])(\d+(?:[.,]\d+)?)\s*(%|[A-Za-z]+)?")


def facts_from(sim_summary: dict) -> list[tuple[float, str]]:
    """Flatten a sim summary into (value, unit class) facts."""
    facts: list[tuple[float, str]] = []

    def unit_of(key: str) -> str:
        k = key.lower()
        if "ms" in k.split("_"):
            return "ms"
        if "wait" in k or "arrival" in k or "deadline" in k or "_min" in k or k in ("t", "at", "created_at"):
            return "minutes"
        if "food" in k or "kits" in k:
            return "kits"
        if "water" in k or "litres" in k:
            return "litres"
        if "rate" in k:
            return "percent"
        return "count"

    def walk(o, key=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        elif isinstance(o, bool) or o is None:
            return
        elif isinstance(o, int | float):
            u = unit_of(key)
            facts.append((float(o), u))
            if u == "percent":
                facts.append((round(o * 100, 1), "percent"))
                facts.append((float(round(o * 100)), "percent"))
    walk(sim_summary)
    return facts


def check_numbers(text: str, facts: list[tuple[float, str]], extra_units: dict[str, str] | None = None) -> list[str]:
    """Return the numbers in `text` that are not supported by `facts` (empty list = all supported)."""
    problems = []
    for m in re.finditer(r"T\+(\d+)", text):  # drill clock times are minutes
        if not any(abs(fv - float(m.group(1))) < 0.051 and fu == "minutes" for fv, fu in facts):
            problems.append(f"{m.group(0)} is not in the simulation results as minutes")
    for m in _NUM.finditer(text):
        raw, unit = m.group(1).replace(",", ""), (m.group(2) or "").lower()
        val = float(raw)
        ucls = next((c for c, words in _UNIT_CLASSES.items() if unit in words), None)
        if extra_units and unit in extra_units:
            ucls = extra_units[unit]
        ok = any(abs(fv - val) < 0.051 and (ucls is None or fu == ucls or (ucls == "count" and fu == "count"))
                 for fv, fu in facts)
        if not ok:
            problems.append(f"{m.group(0).strip()} is not in the simulation results" + ("" if ucls is None else f" as {ucls}"))
    return problems


def explain(client: AgnesClient, sim_summary: dict) -> tuple[dict, CallRecord]:
    msgs = [{"role": "system", "content": EXPLAIN_SYSTEM},
            {"role": "user", "content": json.dumps(sim_summary, ensure_ascii=False)}]
    text, rec = client.chat("explain", EXPLAIN_PROMPT_VERSION, msgs, max_tokens=600)
    problems = check_numbers(text, facts_from(sim_summary))
    return {"text": text.strip(), "verified": not problems, "problems": problems,
            "shown": text.strip() if not problems else None}, rec
