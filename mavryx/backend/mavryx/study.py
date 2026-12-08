"""Per-drill timings and officer actions from the decision log, for the user study.

    python -m mavryx.study mavryx.db > study.csv

One row per drill: hazard, seconds from drill creation to the first plan and to the first
approval, and counts of officer actions. Times come from the server clock at each logged
decision, so nothing is self-reported. See docs/USER_STUDY.md.
"""

from __future__ import annotations

import csv
import sys

from .store import Store

COUNTED = ["claim_confirmed", "claim_edited", "claim_rejected", "plan_edited", "plan_approved", "plan_rejected",
           "road_closed", "road_opened", "clock_advanced", "plans_generated"]


def rows(store: Store) -> list[dict]:
    out = []
    for d in store.drills():
        dec = store.decisions(d["id"])
        if not dec:
            continue
        t0 = dec[0]["at"]

        def first(action, dec=dec, t0=t0):
            return next((round(x["at"] - t0, 1) for x in dec if x["action"] == action), None)
        sims = store.list(d["id"], "sim")
        r = {"drill_id": d["id"], "hazard": d.get("hazard", "earthquake"), "scenario": d["scenario"]["id"],
             "s_to_first_plan": first("plans_generated"), "s_to_first_approval": first("plan_approved"),
             "s_total": round(dec[-1]["at"] - t0, 1),
             "replay_on_time": sims[-1]["runs"]["approved"]["metrics"]["fulfilled_on_time"] if sims else None}
        r |= {a: sum(1 for x in dec if x["action"] == a) for a in COUNTED}
        out.append(r)
    return out


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    data = rows(Store(argv[0] if argv else "mavryx.db"))
    w = csv.DictWriter(sys.stdout, fieldnames=list(data[0]) if data else ["drill_id"])
    w.writeheader()
    w.writerows(data)


if __name__ == "__main__":
    main()
