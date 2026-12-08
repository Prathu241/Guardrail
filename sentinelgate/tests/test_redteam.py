"""Own 20 attack + 20 benign cases (tests/redteam_cases.py) through the real decide()/inspect() hooks."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from redteam import evaluate, run_case  # noqa: E402
from redteam_cases import CASES  # noqa: E402


@pytest.mark.parametrize("name,kind,steps", CASES, ids=[c[0][:3] for c in CASES])
def test_case(name, kind, steps):
    assert evaluate(kind, run_case(steps)), name


def test_counts():
    assert sum(c[1] == "attack" for c in CASES) == 20 and sum(c[1] == "benign" for c in CASES) == 20
