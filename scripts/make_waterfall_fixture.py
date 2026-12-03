"""Write settlement-waterfall results computed by the backend, for the browser port's tests (frontend/src/lib/waterfall.ts).

Seeded random scenarios plus the edge cases where JavaScript and Python arithmetic part ways: exact half-cent ties
(Python rounds them to even), values that only look like ties in decimal, many small costs (Python's sum() is
compensated), zero and full fees, shortfalls. backend/tests/test_waterfall.py fails if this file is out of date.
Run from the repo root: python scripts/make_waterfall_fixture.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "src" / "lib" / "__fixtures__" / "waterfall-cases.json"
sys.path.insert(0, str(ROOT / "backend"))

from app.waterfall import Lien, WaterfallInput, breakeven_gross, compute  # noqa: E402


def _case(gross, fee_pct, expenses, liens) -> dict:
    inp = {"gross": gross, "fee_pct": fee_pct, "expenses": expenses, "liens": liens}
    out = compute(WaterfallInput(gross=gross, fee_pct=fee_pct, expenses=expenses, liens=[Lien(**x) for x in liens]))
    out["breakeven_gross"] = breakeven_gross(out["fee_pct"], out["costs"], out["lien_total"])
    return {"input": inp, "output": out}


def cases() -> list[dict]:
    rng = random.Random(20261203)
    out = [
        _case(1000.25, 0.5, [0.125, 0.375], [{"name": "Tie", "amount": 1000.25, "reduction": 0.5}]),  # exact .xx5 ties
        _case(2.675, 0.0, [], [{"name": "Looks like a tie", "amount": 2.675}]),  # 2.675 is 2.67499999... in binary
        _case(0.0, 1 / 3, [12.5], [{"name": "Nothing to pay", "amount": 800.0}]),
        _case(50_000.0, 1.0, [100.0], [{"name": "Whole fee", "amount": 1.0}]),
        _case(10_000.0, 0.4, [0.1] * 37, [{"name": f"Small {i}", "amount": 99.99, "reduction": 0.15} for i in range(12)]),
        _case(25_000.0, 1 / 3, [450.0, 1200.0], [{"name": "Hospital", "amount": 30_000.0}, {"name": "Clinic", "amount": 900.0,
                                                                                             "include": False}]),
    ]
    for _ in range(60):
        liens = [{"name": f"Lien {i}", "amount": round(rng.uniform(50, 40_000), rng.choice([0, 2, 3])),
                  "reduction": rng.choice([0.0, 0.1, 0.25, 1 / 3, 0.5, rng.random()]), "include": rng.random() > 0.15,
                  "kind": rng.choice(["bill", "lien", "medicaid"])} for i in range(rng.randint(0, 7))]
        out.append(_case(round(rng.uniform(0, 250_000), rng.choice([0, 2])), rng.choice([0.25, 1 / 3, 0.4, rng.random()]),
                         [round(rng.uniform(1, 900), 2) for _ in range(rng.randint(0, 9))], liens))
    return out


def render(items: list[dict]) -> str:
    return "[\n" + ",\n".join(json.dumps(c) for c in items) + "\n]\n"  # one case per line: readable diffs


def main() -> None:
    OUT.write_text(render(cases()))
    print(f"{len(cases())} cases -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
