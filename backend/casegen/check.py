"""Checks a generated case against its gold file, using ClearCase's own deterministic code.

`validate` checks the files: every gold anchor is present in the source it cites, ids resolve, scanned
pages have OCR ground truth. `heuristic_report` runs the no-LLM path (structured + keyword extraction,
the rule-based contradiction and gap detectors, KPIs, stage) over the case as if OCR were perfect and
lines the findings up with the gold: planted issues found, planted issues missed, unplanned findings.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.documents import classify_document, norm_compact
from app.ingest import build_sources

from .layout import page_text


def source_texts(case: dict[str, Any]) -> dict[tuple[str, str], str]:
    """(source_type, source_id) -> the text ClearCase stores for it; documents are keyed per page."""
    b = case["bundle"]
    out = {(s["source_type"], s["source_id"]): s["text"] for s in build_sources(b)}
    for d in case["documents"]:
        for i, pg in enumerate(d["pages"]):
            out[("document", f"{d['id']}#{i + 1}")] = page_text(pg)
    return out


def _ref_text(texts: dict, ref: dict) -> str | None:
    if ref["source_type"] == "document":
        return texts.get(("document", f"{ref['source_id']}#{ref['page']}"))
    return texts.get((ref["source_type"], ref["source_id"]))


def validate(case: dict[str, Any], gold: dict[str, Any]) -> list[str]:
    problems = []
    texts = source_texts(case)
    refs = [(f"fact {f['id']}", r) for f in gold["facts"] for r in f["refs"]]
    refs += [(f"contradiction {c['id']}", r) for c in gold["contradictions"] for r in c["refs"]]
    refs += [(f"gap {g['id']}", r) for g in gold["gaps"] for r in g["refs"]]
    refs += [(f"qa {q['q']}", r) for q in gold["qa"] for r in q["refs"]]
    for label, r in refs:
        text = _ref_text(texts, r)
        if text is None:
            problems.append(f"{label}: unknown source {r['source_type']}/{r['source_id']} page {r.get('page')}")
        elif norm_compact(r["quote"]) not in norm_compact(text):
            problems.append(f"{label}: anchor not in {r['source_type']}/{r['source_id']}: {r['quote'][:70]}")
    for f in gold["facts"]:
        if not f["refs"]:
            problems.append(f"fact {f['id']} has no source")
    for d in case["documents"]:
        for i, pg in enumerate(d["pages"]):
            if pg["scan"] and str(i + 1) not in gold["ocr_truth"].get(d["id"], {}):
                problems.append(f"{d['id']} page {i + 1}: scanned page without OCR ground truth")
    today = gold["anchor_date"]
    b = case["bundle"]
    dated = [("note", x["id"], x["date"]) for x in b["notes"]] + [("communication", x["id"], x["date"]) for x in b["communications"]]
    dated += [("expense", x["id"], x["date"]) for x in b["expenses"]] + [("document", d["id"], d["received_at"][:10]) for d in case["documents"]]
    dated += [("task", t["id"], t["completed_at"]) for t in b["tasks"] if t["completed_at"]]
    for kind, sid, day in dated:
        if day > today:
            problems.append(f"{kind} {sid} is dated {day}, after the case's today ({today})")
    if b["matter"]["statute_of_limitations"] <= today and b["matter"]["stage"] != "Litigation":
        problems.append("statute of limitations has run without a suit")
    missing = set(gold["plants"]) - {x["id"] for x in gold["contradictions"] + gold["gaps"]}
    if missing:
        problems.append(f"plants without a gold entry: {sorted(missing)}")
    return problems


# ---------------------------------------------------------------- the no-LLM pipeline, in memory

def heuristic_facts(case: dict[str, Any]) -> tuple[list[dict], list[dict], list[dict]]:
    """Facts as ClearCase's heuristic mode would produce them, with perfect OCR. Returns (facts, docs, sources)."""
    from app.agents.extraction import heuristic_doc_facts, heuristic_facts as note_facts, structured_facts

    b = case["bundle"]
    sources = build_sources(b)
    contact_names = [c["name"] for c in b["contacts"] if c.get("name")]
    facts = [f.model_dump() for f in structured_facts(sources, contact_names) + note_facts(sources)]
    docs = []
    for d in case["documents"]:
        doc = {"id": d["id"], "name": d["name"], "folder": d["folder"], "doc_type": classify_document(d["name"], d["folder"]),
               "received_at": d["received_at"], "page_count": len(d["pages"])}
        docs.append(doc)
        pages = [{"page": i + 1, "text": page_text(pg)} for i, pg in enumerate(d["pages"])]
        facts += [f.model_dump() for f in heuristic_doc_facts(doc, pages)]
    src_dates = {(s["source_type"], s["source_id"]): s["date"] for s in sources}
    doc_dates = {d["id"]: d["received_at"][:10] for d in docs}
    for f in facts:
        f["verify_status"] = "supported"
        sd = doc_dates.get(f["source_id"]) if f["source_type"] == "document" else src_dates.get((f["source_type"], f["source_id"]))
        known = sd if f["source_type"] in ("document", "note", "communication", "expense") else (f.get("date") or sd)
        f["known_at"] = (known or "")[:10] or None
    return facts, docs, sources


def _issue_sources(issue: dict, by_id: dict[str, dict]) -> set[tuple[str, str]]:
    out = set()
    for fid in issue.get("related_fact_ids") or []:
        f = by_id.get(fid)
        if f:
            out.add((f["source_type"], f["source_id"]))
    for e in issue.get("evidence_for") or []:
        out.add((e["source_type"], e["source_id"]))
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _matches(gold_item: dict, issue: dict, by_id: dict) -> bool:
    if issue["kind"] not in gold_item["accept"]:
        return False
    if gold_item.get("entity"):
        ent = _norm(gold_item["entity"])
        hay = _norm((issue.get("entity") or "") + " " + issue.get("title", ""))
        if ent[:10] in hay:
            return True
        if issue["kind"] in ("records", "records_for_bill", "bill"):
            return False
    if gold_item.get("window"):
        a, b = gold_item["window"]
        ev = [e.get("date") for e in issue.get("evidence_for", []) if e.get("date")]
        return len(ev) == 2 and ev[0] <= b and ev[1] >= a
    if gold_item["kind"] in ("imaging", "procedure"):
        return True
    gold_src = {(r["source_type"], r["source_id"]) for r in gold_item["refs"]}
    return bool(gold_src & _issue_sources(issue, by_id))


def heuristic_report(case: dict[str, Any], gold: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    from app.agents import code_agents, kpi, stage
    from app.xray import contradictions, gaps

    facts, docs, sources = heuristic_facts(case)
    by_id = {f["fact_id"]: f for f in facts}
    today = today or date.fromisoformat(gold["anchor_date"])
    attention = code_agents.attention(sources, today=today)
    found_c = contradictions.detect(facts, use_llm=False)
    found_g, _ = gaps.detect(facts, docs, case["bundle"], attention=attention)

    def line_up(gold_items: list[dict], found: list[dict]) -> dict:
        hit, missed, used = [], [], set()
        for g in gold_items:
            m = next((i for i in found if i["id"] not in used and _matches(g, i, by_id)), None)
            if m:
                used.add(m["id"])
                hit.append(g["id"])
            else:
                missed.append(g["id"])
        extra = [f"{i['kind']}: {i['title']}" for i in found if i["id"] not in used]
        return {"found": hit, "missed": missed, "unplanned": extra}

    dated = sorted([f for f in facts if f.get("date")], key=lambda f: f["date"], reverse=True)
    st, _ = stage.code_stage(dated)
    money = gold["money"]
    kpis = {
        "case_value": (kpi.case_value(facts)["value"], money["case_value"]),
        "coverage": (kpi._coverage_code([f for f in facts if f["type"] in ("coverage", "lien")])["value"], money["coverage_per_person"]),
        "specials": (kpi.medical_specials(facts)["value"], money["specials_field"]),
        "firm_spend": (kpi.firm_spend(facts)["value"], money["firm_spend"]),
    }
    doi = contradictions.incident_date(facts)
    return {
        "contradictions": line_up(gold["contradictions"], found_c),
        "gaps": line_up(gold["gaps"], found_g),
        "kpis": {k: {"got": got, "want": want, "ok": got is not None and abs(float(got) - float(want)) < 0.01}
                 for k, (got, want) in kpis.items()},
        "stage": {"got": st, "want": gold["stage"], "ok": st == gold["stage"]},
        "incident_date": {"got": doi and doi["date"], "want": gold["incident_date"], "ok": bool(doi) and doi["date"] == gold["incident_date"]},
        "facts": len(facts),
    }
