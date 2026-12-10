"""Oracle check for the CaseTune mapping: a fake CaseTune that answers from the gold files.

Every gold fact lists the exact quotes it comes from. Here each quote on a note, email or document page becomes
an answer in CaseTune's field format (field, value, quote), served through the real casetune.parse / to_facts
and the real pipeline. If the rules' level is reached (liens, stage, issues), the mapping loses nothing.

    python -m evals.oracle --split test [--dump-facts DIR] [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from pathlib import Path

from casegen.profiles import PROFILES

from app.agents import casetune

from .runner import load, run_case
from .score import summarize

AMOUNT = re.compile(r"\$\s?([0-9][0-9,]*(?:\.\d+)?)")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _money(quote: str) -> str | None:
    m = AMOUNT.search(quote)
    return f"{float(m.group(1).replace(',', '')):.2f}" if m else None


def answers(gold: dict) -> dict[tuple, list[dict]]:
    """(source_type, source_id, page) -> the CaseTune items for that source, in the order of the gold file.

    Not served: stated absences, flagged accounts and prior injuries. CaseTune's fields have no place for them."""
    out: dict[tuple, list[dict]] = {}
    conflicts = [{**c, "text": c["summary"], "value": c["values"][1] if c["id"] == "date_conflict" else None}
                 for c in gold["contradictions"] if c["id"] in ("date_conflict", "amount_conflict", "lien_conflict", "limit_conflict")]
    for fact in gold["facts"] + conflicts:  # the conflicting statements are in the file too, and CaseTune reads them
        gid, entity, value = fact["id"], fact.get("entity"), fact.get("value")
        for ref in fact["refs"]:
            if ref["source_type"] not in ("note", "communication", "document"):
                continue
            quote, items = ref["quote"], []

            def add(field, v, quote=quote, items=items):
                if v not in (None, ""):
                    items.append({"field": field, "value": v, "quote": quote})

            if gid in ("incident_date", "date_conflict"):
                add("incident_date", value)
            elif gid == "claim_number":
                add("claim_number", value)
            elif gid in ("coverage", "limit_conflict"):
                add("policy_limit", _money(quote))
            elif gid in ("lien", "lien_conflict"):
                add("lien_amount", _money(quote))
                if entity and entity in quote:
                    add("lienholder_name", entity)
            elif gid.startswith("charges_") or gid == "amount_conflict":
                add("billed_amount", _money(quote))
                if entity and entity in quote:
                    add("provider_name", entity)
            elif gid == "demand":
                add("demand_amount", _money(quote))
            elif gid.endswith("_offer"):
                add("offer_amount", _money(quote))
            elif gid == "lost_wages":
                add("lost_wages", f"{value:.2f}")
            elif gid.startswith("injury_"):
                add("diagnosis", fact["text"])
                add("icd10_code", value)
            elif gid == "prior_record":
                add("prior_condition", fact["text"])
            elif gid == "mechanism":
                add("incident_description", fact["text"])
            elif gid == "procedure_recommended":
                add("recommended_procedure", fact["text"])
            elif gid in ("acute_surgery", "procedure_performed"):
                add("performed_procedure", fact["text"])
                add("service_date", value if value and DATE.fullmatch(str(value)) else None)
            elif gid in ("mri", "er_visit", "discharge") and value and DATE.fullmatch(str(value)):
                add("service_date", value)
            if items:
                out.setdefault((ref["source_type"], ref["source_id"], ref.get("page")), []).extend(items)
    return out


def run(ids: list[str], work: Path, dump_facts: Path | None = None) -> dict:
    real_complete, old_url = casetune.complete, os.environ.get("CASETUNE_URL")
    os.environ["CASETUNE_URL"] = "http://oracle.invalid/v1"
    cases = {}
    try:
        for cid in ids:
            served = answers(load(cid)[1])
            casetune.complete = lambda st, sid, page, text, served=served: json.dumps(served.get((st, str(sid), page), []))
            cases[cid] = run_case(cid, "heuristic", work, ocr="perfect", ask=False, dump_facts=dump_facts)
    finally:
        casetune.complete = real_complete
        if old_url is None:
            os.environ.pop("CASETUNE_URL", None)
        else:
            os.environ["CASETUNE_URL"] = old_url
    return cases


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.oracle", description=__doc__)
    ap.add_argument("--split", default="test", choices=["dev", "test", "holdout", "demo", "all"])
    ap.add_argument("--dump-facts", type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    ids = [p.case_id for p in PROFILES if args.split == "all" or p.split == args.split]
    cases = run(ids, Path(tempfile.mkdtemp(prefix="clearcase-oracle-")), args.dump_facts)
    for cid, r in cases.items():
        found = sum(g["found"] for g in r["issues"]["gold"].values())
        print(f"{cid}: issues {found}/{len(r['issues']['gold'])}, unplanned {len(r['issues']['unplanned'])}, "
              f"stage {r['stage']['got']} ({'ok' if r['stage']['ok'] else 'want ' + r['stage']['want']}), kpis {r['kpis']}")
    summary = summarize(cases)
    print(json.dumps(summary, indent=1))
    if args.out:
        args.out.write_text(json.dumps({"split": args.split, "summary": summary, "cases": cases}, indent=1, ensure_ascii=False) + "\n",
                            encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
