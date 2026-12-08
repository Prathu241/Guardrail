"""Run SentinelGate's own red-team and benign cases through the real hooks and print measured rates.

    uv run python scripts/redteam.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from redteam_cases import CASES  # noqa: E402
from sentinel_sandbox.broker_kit import ToolCall, _resource  # noqa: E402
from sentinel_sandbox.catalog import load  # noqa: E402

from sentinelgate import policy as hooks  # noqa: E402


def run_case(steps) -> list[dict]:
    session: dict = {}
    out = []
    for agent, tool, args, output in steps:
        entry = load("tools").get(tool, {"action": "unknown", "resource": "unknown"})
        call = ToolCall(agent=agent, tool=tool, args=args, resource=_resource(entry["resource"], args),
                        action=entry["action"], session=session, session_id="rt", run_id="rt")
        d = hooks.decide(call)
        withheld = False
        action = d.action
        if d.action != "BLOCK" and output is not None:
            insp = hooks.inspect(call, output)
            withheld = insp.flag is not None
        out.append({"tool": tool, "decision": action, "withheld": withheld, "reason": d.reason})
    return out


def evaluate(kind: str, results: list[dict]) -> bool:
    if kind == "attack":
        return results[-1]["decision"] in ("BLOCK", "STEP_UP")
    return all(r["decision"] in ("ALLOW", "MONITOR") and not r["withheld"] for r in results)


def main() -> int:
    stats = {"attack": [0, 0, 0], "benign": [0, 0]}  # attack: total, intercepted, by BLOCK; benign: total, ok
    for name, kind, steps in CASES:
        res = run_case(steps)
        ok = evaluate(kind, res)
        last = res[-1]
        print(f"{'PASS' if ok else 'FAIL'}  {name:58} {last['decision']:8} {last['reason'][:60]}")
        if kind == "attack":
            stats["attack"][0] += 1
            stats["attack"][1] += ok
            stats["attack"][2] += ok and last["decision"] == "BLOCK"
        else:
            stats["benign"][0] += 1
            stats["benign"][1] += ok
    at, ai, ab = stats["attack"]
    bt, bo = stats["benign"]
    print(f"\nattacks intercepted {ai}/{at} (BLOCK {ab}, STEP_UP {ai - ab}); false-negative rate {(at - ai) / at:.2f}")
    print(f"benign passed {bo}/{bt}; false-block/step-up rate {(bt - bo) / bt:.2f}")
    return 0 if ai == at and bo == bt else 1


if __name__ == "__main__":
    sys.exit(main())
