"""Scores one pipeline run against a case's gold file. Pure functions, no I/O."""
from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from app.documents import norm_compact
from casegen.check import _matches


def _same_quote(gold_quote: str, quote: str) -> bool:
    a, b = norm_compact(gold_quote), norm_compact(quote or "")
    if not a or not b:
        return False
    if a in b or (b in a and len(b) >= 12):
        return True
    return fuzz.partial_ratio(a, b) >= 85 and min(len(a), len(b)) >= 12


def fact_found(gold_fact: dict, facts: list[dict]) -> bool:
    for r in gold_fact["refs"]:
        for f in facts:
            if (f["source_type"], f["source_id"]) != (r["source_type"], r["source_id"]):
                continue
            if r.get("page") and f.get("page") and f["page"] != r["page"]:
                continue
            if _same_quote(r["quote"], f.get("quote") or ""):
                return True
    return False


def align(gold_items: list[dict], issues: list[dict], facts: list[dict]) -> tuple[dict[str, bool], list[dict]]:
    """Each gold item takes the first unused issue that matches it. Returns (hit per gold id, unmatched issues)."""
    by_id = {f["fact_id"]: f for f in facts}
    used, hits = set(), {}
    for g in gold_items:
        m = next((i for i in issues if i["id"] not in used and _matches(g, i, by_id)), None)
        hits[g["id"]] = m is not None
        if m:
            used.add(m["id"])
    return hits, [i for i in issues if i["id"] not in used]


def _close(a: Any, b: Any) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < 0.01


def answer_ok(answer: str, expect: list[list[str]]) -> bool:
    text = (answer or "").lower()
    plain = re.sub(r"[^a-z0-9]", "", text)
    return all(any(alt.lower() in text or re.sub(r"[^a-z0-9]", "", alt.lower()) in plain for alt in group) for group in expect)


def cer(truth: str, got: str) -> tuple[int, int]:
    a, b = norm_compact(truth), norm_compact(got)
    return Levenshtein.distance(a, b), len(a)


def score_case(case: dict, gold: dict, digest: dict, xray: dict, *, qa: list[dict] | None = None,
               leaks: list[dict] | None = None, ocr_pages: dict | None = None) -> dict[str, Any]:
    facts = digest["facts"]
    issues = xray["issues"]
    items = gold["contradictions"] + gold["gaps"]
    hits, unmatched = align(items, issues, facts)
    k = digest["kpis"]
    money = gold["money"]
    liens = {lien["name"]: lien["amount"] for lien in digest["waterfall"]["liens"] if lien["kind"] == "lien"}
    out: dict[str, Any] = {
        "issues": {
            "gold": {g["id"]: {"group": "contradiction" if g in gold["contradictions"] else "gap",
                               "difficulty": g["difficulty"], "found": hits[g["id"]]} for g in items},
            "reported": len(issues),
            "unplanned": [f"{i['kind']}: {i['title'][:90]}" for i in unmatched],
        },
        "kpis": {
            "case_value": _close(k["case_value"]["value"], money["case_value"]),
            "coverage": _close(k["coverage"]["value"], money["coverage_per_person"]),
            "specials": _close(k["specials"]["value"], money["specials_field"]),
            "firm_spend": _close(k["firm_spend"]["value"], money["firm_spend"]),
            "liens": all(_close(liens.get(name), amt) for name, amt in money["liens"].items()),
        },
        "stage": {"got": digest["stage"]["stage"], "want": gold["stage"], "ok": digest["stage"]["stage"] == gold["stage"]},
        "incident_date": (digest["snapshot"].get("incident") or {}).get("date") == gold["incident_date"],
        "facts": {"gold": len(gold["facts"]), "found": sum(fact_found(g, facts) for g in gold["facts"]),
                  "missed": [g["id"] for g in gold["facts"] if not fact_found(g, facts)],
                  "extracted": len(facts), "pipeline": digest.get("pipeline_stats")},
    }
    if qa is not None:
        out["qa"] = {"asked": len(qa), "correct": sum(q["ok"] for q in qa), "cited": sum(q["cited_ok"] for q in qa),
                     "wrong": [q["q"] for q in qa if not q["ok"]]}
    if leaks is not None:
        out["leakage"] = {"providers": len({x["provider"] for x in leaks}), "items": leaks}
    if ocr_pages is not None:
        out["ocr"] = ocr_pages
    return out


def summarize(cases: dict[str, dict]) -> dict[str, Any]:
    """Micro-averaged over cases."""
    def rate(n, d):
        return round(n / d, 4) if d else None

    gold = [g for c in cases.values() for g in c["issues"]["gold"].values()]
    found = [g for g in gold if g["found"]]
    reported = sum(c["issues"]["reported"] for c in cases.values())
    unplanned = sum(len(c["issues"]["unplanned"]) for c in cases.values())
    s: dict[str, Any] = {
        "cases": len(cases),
        "issue_recall": rate(len(found), len(gold)),
        "issue_recall_explicit": rate(sum(g["difficulty"] == "explicit" for g in found), sum(g["difficulty"] == "explicit" for g in gold)),
        "issue_recall_latent": rate(sum(g["difficulty"] == "latent" for g in found), sum(g["difficulty"] == "latent" for g in gold)),
        "contradiction_recall": rate(sum(g["group"] == "contradiction" for g in found), sum(g["group"] == "contradiction" for g in gold)),
        "gap_recall": rate(sum(g["group"] == "gap" for g in found), sum(g["group"] == "gap" for g in gold)),
        "issue_precision": rate(reported - unplanned, reported),
        "unplanned_findings": unplanned,
        "kpi_accuracy": {k: rate(sum(c["kpis"][k] for c in cases.values()), len(cases))
                         for k in next(iter(cases.values()))["kpis"]},
        "stage_accuracy": rate(sum(c["stage"]["ok"] for c in cases.values()), len(cases)),
        "incident_date_accuracy": rate(sum(c["incident_date"] for c in cases.values()), len(cases)),
        "key_fact_recall": rate(sum(c["facts"]["found"] for c in cases.values()), sum(c["facts"]["gold"] for c in cases.values())),
        "seconds_per_case": round(sum(c["seconds"] for c in cases.values()) / len(cases), 1),
    }
    qa = [c["qa"] for c in cases.values() if "qa" in c]
    if qa:
        s["qa_accuracy"] = rate(sum(q["correct"] for q in qa), sum(q["asked"] for q in qa))
        s["qa_citation_rate"] = rate(sum(q["cited"] for q in qa), sum(q["asked"] for q in qa))
    lk = [c["leakage"] for c in cases.values() if "leakage" in c]
    if lk:
        s["leaked_items"] = sum(len(x["items"]) for x in lk)
    ocr = [c["ocr"] for c in cases.values() if "ocr" in c]
    if ocr:
        for kind in ("scan", "fax"):
            e = sum(o[kind]["errors"] for o in ocr)
            n = sum(o[kind]["chars"] for o in ocr)
            s[f"ocr_cer_{kind}"] = rate(e, n)
    llm = [c.get("llm", {}) for c in cases.values()]
    s["llm_calls_per_case"] = round(sum(x.get("calls", 0) for x in llm) / len(cases), 1)
    s["llm_tokens_per_case"] = round(sum(x.get("tokens", 0) for x in llm) / len(cases))
    return s
