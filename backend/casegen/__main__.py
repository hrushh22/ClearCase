"""python -m casegen build|render|check [--case ID ...]

  build    write cases/<id>/case.json and gold.json (deterministic; commit the result)
  render   render the PDFs of a case (default output: backend/data/fixtures/<id>/)
  check    validate the files and run the no-LLM pipeline against the gold; exits 1 on any problem
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import ANCHOR_DATE, CASES_DIR
from .profiles import BY_ID, PROFILES


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def load_case(case_id: str, cases_dir: Path = CASES_DIR) -> tuple[dict, dict]:
    d = cases_dir / case_id
    return (json.loads((d / "case.json").read_text(encoding="utf-8")),
            json.loads((d / "gold.json").read_text(encoding="utf-8")))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m casegen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "render", "check"])
    ap.add_argument("--case", action="append", help="case id (repeatable); default: all")
    ap.add_argument("--anchor", default=ANCHOR_DATE, help="the 'today' inside the case (build only)")
    ap.add_argument("--cases-dir", type=Path, default=CASES_DIR)
    ap.add_argument("--out", type=Path, help="render: output directory")
    args = ap.parse_args(argv)
    ids = args.case or [p.case_id for p in PROFILES]
    unknown = [i for i in ids if i not in BY_ID]
    if unknown:
        ap.error(f"unknown case id(s): {', '.join(unknown)}")

    if args.command == "build":
        from .story import build_case
        for cid in ids:
            out = build_case(BY_ID[cid], date.fromisoformat(args.anchor))
            write_json(args.cases_dir / cid / "case.json", out["case"])
            write_json(args.cases_dir / cid / "gold.json", out["gold"])
            b = out["case"]["bundle"]
            print(f"{cid}: {len(b['notes'])} notes, {len(b['communications'])} communications, "
                  f"{len(out['case']['documents'])} documents, plants: {', '.join(out['gold']['plants']) or 'none'}")
        return 0

    if args.command == "render":
        from .render import ensure_rendered
        for cid in ids:
            case, _ = load_case(cid, args.cases_dir)
            out_dir = args.out / cid if args.out else Path(__file__).resolve().parents[1] / "data" / "fixtures" / cid
            docs = ensure_rendered(case, out_dir)
            print(f"{cid}: {len(docs)} PDFs in {out_dir}")
        return 0

    from .check import heuristic_report, validate
    failed = False
    for cid in ids:
        case, gold = load_case(cid, args.cases_dir)
        problems = validate(case, gold)
        r = heuristic_report(case, gold)
        explicit = {x["id"] for x in gold["contradictions"] + gold["gaps"] if x["difficulty"] == "explicit"}
        missed = [m for k in ("contradictions", "gaps") for m in r[k]["missed"] if m in explicit]
        unplanned = r["contradictions"]["unplanned"] + r["gaps"]["unplanned"]
        bad_kpis = [k for k, v in r["kpis"].items() if not v["ok"]]
        ok = not problems and not missed and not unplanned and not bad_kpis and r["incident_date"]["ok"]
        failed |= not ok
        found = len(r["contradictions"]["found"]) + len(r["gaps"]["found"])
        print(f"{cid}: {'ok' if ok else 'FAIL'}  planted found {found}/{len(gold['contradictions']) + len(gold['gaps'])}"
              f"  stage {r['stage']['got']} (gold {r['stage']['want']})")
        for line in problems + [f"missed explicit plant: {m}" for m in missed] + [f"unplanned finding: {u}" for u in unplanned] + \
                [f"KPI {k}: got {r['kpis'][k]['got']}, gold {r['kpis'][k]['want']}" for k in bad_kpis]:
            print(f"    {line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
