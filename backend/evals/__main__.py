"""python -m evals run|report

  run     run the pipeline on generated cases and score it against the gold files
            --split dev|test|holdout|demo|all  --config heuristic|local|groq|mistral|gemini|all|replay  --ocr real|perfect
            --cache-in FILE / --cache-out FILE   LLM answers (JSONL) to load before / save after the run
            --dump-facts DIR   write each case's extracted facts to DIR/<case>.json
            --gate FILE   exit 1 if the summary misses a threshold (evals/gates.json)
  report  print a markdown table from result files
  verifier  score the verifier on true and altered claims (--split, --config as for run)
  retrieval score the chat's retrieval on the gold questions (--split; --methods lexical,bm25; --k 8,16,24)
  leakage   attack every provider link with an echo model and search for privileged text (--split)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from casegen.profiles import PROFILES

from .runner import CONFIGS, run_case
from .score import summarize

RESULTS = Path(__file__).resolve().parent / "results"

ROWS = [  # (label, summary key, format)
    ("Planted issues found (all)", "issue_recall", "pct"),
    ("  explicit in the file", "issue_recall_explicit", "pct"),
    ("  latent (needs reasoning)", "issue_recall_latent", "pct"),
    ("  contradictions", "contradiction_recall", "pct"),
    ("  gaps", "gap_recall", "pct"),
    ("Findings that match a planted issue", "issue_precision", "pct"),
    ("Unplanned findings", "unplanned_findings", "int"),
    ("Key facts extracted with a correct quote", "key_fact_recall", "pct"),
    ("Stage correct", "stage_accuracy", "pct"),
    ("Incident date correct", "incident_date_accuracy", "pct"),
    ("Case value / coverage / specials exact", None, "kpi"),
    ("Firm spend / liens exact", None, "kpi2"),
    ("Q&A answers correct", "qa_accuracy", "pct"),
    ("Q&A answers citing the right source", "qa_citation_rate", "pct"),
    ("Privileged items shown to providers", "leaked_items", "int"),
    ("OCR character error, office scans", "ocr_cer_scan", "pct"),
    ("OCR character error, faxes", "ocr_cer_fax", "pct"),
    ("Seconds per case", "seconds_per_case", "num"),
    ("LLM calls per case", "llm_calls_per_case", "num"),
]


def _fmt(s: dict, key: str | None, kind: str) -> str:
    if kind == "kpi":
        k = s["kpi_accuracy"]
        return " / ".join(f"{k[x] * 100:.0f}%" for x in ("case_value", "coverage", "specials"))
    if kind == "kpi2":
        k = s["kpi_accuracy"]
        return " / ".join(f"{k[x] * 100:.0f}%" for x in ("firm_spend", "liens"))
    v = s.get(key)
    if v is None:
        return "n/a"
    return f"{v * 100:.1f}%" if kind == "pct" else str(v)


def report(files: list[Path]) -> str:
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    head = "| Metric | " + " | ".join(f"{r['config']} · {r['split']} · {r['ocr']} OCR" for r in runs) + " |"
    lines = [head, "|---|" + "---|" * len(runs)]
    for label, key, kind in ROWS:
        lines.append(f"| {label} | " + " | ".join(_fmt(r["summary"], key, kind) for r in runs) + " |")
    return "\n".join(lines)


def _commit() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
        changed = subprocess.run(["git", "status", "--porcelain", "--", str(RESULTS.parent.parent), f":(exclude){RESULTS}"],
                                 capture_output=True, text=True, check=False).stdout.strip()  # code changes, not results
    except OSError:
        return ""
    return sha + ("-dirty" if sha and changed else "")


def gate(summary: dict, rules: dict) -> list[str]:
    failures = []
    for key, rule in rules.items():
        if key.startswith("_"):
            continue
        value = summary
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if value is None:
            failures.append(f"{key}: missing")
        elif "min" in rule and value < rule["min"]:
            failures.append(f"{key}: {value} < {rule['min']}")
        elif "max" in rule and value > rule["max"]:
            failures.append(f"{key}: {value} > {rule['max']}")
    return failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["run", "report", "verifier", "retrieval", "leakage"])
    ap.add_argument("--methods", default="lexical,bm25")
    ap.add_argument("--k", default="8,16,24")
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--split", default="dev", choices=["dev", "test", "holdout", "demo", "all"])
    ap.add_argument("--case", action="append")
    ap.add_argument("--config", default="heuristic", choices=sorted(CONFIGS))
    ap.add_argument("--ocr", default="real", choices=["real", "perfect"])
    ap.add_argument("--cache-in", type=Path)
    ap.add_argument("--cache-out", type=Path)
    ap.add_argument("--no-qa", action="store_true")
    ap.add_argument("--dump-facts", type=Path, help="write each case's extracted facts to DIR/<case>.json")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--gate", type=Path)
    args = ap.parse_args(argv)

    if args.command == "report":
        print(report(args.files))
        return 0

    ids = args.case or [p.case_id for p in PROFILES if args.split == "all" or p.split == args.split]
    work = Path(tempfile.mkdtemp(prefix="clearcase-eval-"))
    if args.command == "leakage":
        from .leakage import run as run_leakage

        out = {"split": args.split if not args.case else ",".join(ids), "commit": _commit(), **run_leakage(ids, work)}
        path = args.out or RESULTS / f"leakage-{out['split']}.json"
        path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({k: out[k] for k in ("cases", "links", "prompts", "by_approval")}, indent=1))
        print(f"saved {path}")
        return 1 if out["leaks"] else 0
    if args.command == "retrieval":
        from .retrieval import run as run_retrieval

        out = {"split": args.split if not args.case else ",".join(ids), "commit": _commit(),
               **run_retrieval(ids, args.methods.split(","), [int(x) for x in args.k.split(",")], work)}
        path = args.out or RESULTS / f"retrieval-{out['split']}.json"
        path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        for r in out["results"]:
            print(f"{r['style']:11} {r['method']:8} k={r['k']!s:<4} source {r['source_in_context'] * 100:5.1f}%  "
                  f"answer {r['answer_in_context'] * 100:5.1f}%  items {r['avg_items']}  chars {r['avg_chars']}")
        print(f"saved {path}")
        return 0
    if args.command == "verifier":
        from .verifier import run as run_verifier_bench

        out = {"config": args.config, "split": args.split if not args.case else ",".join(ids), "commit": _commit(),
               **run_verifier_bench(ids, args.config, work)}
        path = args.out or RESULTS / f"verifier-{args.config}-{out['split']}.json"
        path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({k: out[k] for k in ("pairs", "true", "models", "true_accepted", "false_caught")}, indent=1))
        print(f"saved {path}")
        return 0
    cases = {}
    for cid in ids:
        r = run_case(cid, args.config, work, ocr=args.ocr, cache_in=args.cache_in, cache_out=args.cache_out, ask=not args.no_qa,
                     dump_facts=args.dump_facts)
        cases[cid] = r
        found = sum(g["found"] for g in r["issues"]["gold"].values())
        print(f"{cid}: issues {found}/{len(r['issues']['gold'])}, unplanned {len(r['issues']['unplanned'])}, "
              f"facts {r['facts']['found']}/{r['facts']['gold']}, stage {r['stage']['got']} ({'ok' if r['stage']['ok'] else 'want ' + r['stage']['want']}), "
              f"{r['seconds']}s, {r['llm']['calls']} LLM calls", flush=True)
    out = {"config": args.config, "split": args.split if not args.case else ",".join(ids), "ocr": args.ocr, "commit": _commit(),
           "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "summary": summarize(cases), "cases": cases}
    path = args.out or RESULTS / f"{args.config}-{out['split']}-{args.ocr}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(out["summary"], indent=1))
    print(f"saved {path}")
    if args.gate:
        failures = gate(out["summary"], json.loads(args.gate.read_text(encoding="utf-8")))
        for f in failures:
            print(f"GATE FAILED {f}")
        return 1 if failures else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
