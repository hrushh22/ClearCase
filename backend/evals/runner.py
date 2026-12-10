"""Runs the real ClearCase pipeline on one generated case, in isolation, and scores it.

Each case gets a fresh SQLite database. The source is CLIO_SOURCE=fixture. `ocr="real"` uses RapidOCR (results
cached by file hash under backend/data/ocr). `ocr="perfect"` replaces OCR with the ground truth, to separate OCR
errors from everything else. LLM answers can be imported from and exported to a JSONL file, so a recorded run
can be replayed later with no keys (LLM_REPLAY_ONLY=1).
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from casegen import CASES_DIR
from casegen.layout import STYLES, text_width

from .score import answer_ok, cer, score_case

LLM_KEYS = ("GEMINI_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "LOCAL_LLM_URL")


def _only(*keep: str) -> dict[str, str]:
    return {k: "" for k in LLM_KEYS if k not in keep}


CONFIGS = {
    # name -> environment overrides ("" clears a key)
    "heuristic": _only(),
    "groq": _only("GROQ_API_KEY"),
    "mistral": _only("MISTRAL_API_KEY"),
    "gemini": _only("GEMINI_API_KEY"),
    "local": _only("LOCAL_LLM_URL"),  # an OpenAI-compatible server on this machine, e.g. llama.cpp
    "all": {},
    "replay": {**{k: "" for k in LLM_KEYS}, "LLM_REPLAY_ONLY": "1"},
}


@contextmanager
def _env(values: dict[str, str]):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def load(case_id: str) -> tuple[dict, dict]:
    d = CASES_DIR / case_id
    return json.loads((d / "case.json").read_text(encoding="utf-8")), json.loads((d / "gold.json").read_text(encoding="utf-8"))


def _perfect_ocr(case: dict, docs: list[dict]):
    """An _ocr_page replacement that returns the ground-truth lines with their drawn positions."""
    by_path = {d["local_path"]: spec for d, spec in zip(docs, case["documents"], strict=True)}

    def ocr_page(page) -> tuple[str, list[dict]]:
        spec = by_path[page.parent.name]["pages"][page.number]
        words = []
        for line in spec["lines"]:
            if line["s"] == "rule" or not line["t"]:
                continue
            size = STYLES[line["s"]][1]
            words.append({"t": line["t"], "b": [line["x"], round(line["y"] - size * 0.8, 1),
                                                round(line["x"] + text_width(line["t"], line["s"]), 1), round(line["y"] + size * 0.25, 1)],
                          "c": 1.0})
        return "\n".join(w["t"] for w in words), words
    return ocr_page


def _ocr_errors(case: dict, gold: dict) -> dict:
    from app import db

    kinds = {(d["id"], i + 1): ("fax" if p["scan"] == "fax" else "scan")
             for d in case["documents"] for i, p in enumerate(d["pages"]) if p["scan"]}
    out = {"scan": {"errors": 0, "chars": 0}, "fax": {"errors": 0, "chars": 0}}
    for r in db.query("SELECT doc_id, page, text FROM doc_pages WHERE method='ocr'"):
        kind = kinds.get((r["doc_id"], r["page"]))
        if kind:
            e, n = cer(gold["ocr_truth"][r["doc_id"]][str(r["page"])], r["text"])
            out[kind]["errors"] += e
            out[kind]["chars"] += n
    return out


def _leaks(digest: dict, gold: dict) -> list[dict]:
    """Items a provider would be shown by default that contain privileged or another provider's amounts."""
    from app import db
    from app.agents.share_policy import propose, provider_contacts

    bundle = db.get_setting("bundle", {})
    out = []
    for prov in provider_contacts(bundle):
        others = [a for name, amounts in gold["provider_private"].items() if name != prov["name"] for a in amounts]
        for c in propose(digest, prov)["candidates"]:
            if c["suggested"] != "share":
                continue
            hit = [s for s in gold["privileged"] + others if s in c["text"]]
            if hit:
                out.append({"provider": prov["name"], "text": c["text"][:160], "leaked": hit})
    return out


def _qa(gold: dict) -> list[dict]:
    from app.chat import attorney_chat

    out = []
    for q in gold["qa"]:
        r = attorney_chat(q["q"])
        cited = {(c.get("source_type"), str(c.get("source_id"))) for c in r.get("citations") or []}
        want = {(x["source_type"], x["source_id"]) for x in q["refs"]}
        out.append({"q": q["q"], "answer": r.get("answer", "")[:400], "ok": answer_ok(r.get("answer", ""), q["expect"]),
                    "cited_ok": bool(cited & want)})
    return out


def run_case(case_id: str, config: str, work: Path, ocr: str = "real", cache_in: Path | None = None,
             cache_out: Path | None = None, ask: bool = True, dump_facts: Path | None = None) -> dict[str, Any]:
    import app.db as db
    import app.documents as documents
    import app.llm as llm
    from app import digest as digest_mod
    from app.xray import service as xray

    case, gold = load(case_id)
    work.mkdir(parents=True, exist_ok=True)
    dbfile = work / f"{case_id}.db"
    dbfile.unlink(missing_ok=True)
    env = {"CLIO_SOURCE": "fixture", "FIXTURE_CASE": case_id, "DATABASE_URL": f"sqlite:///{dbfile}",
           "ACCOUNTS": "0", "AUTO_SYNC_ON_START": "0", "SIGNING_KEY_PATH": str(work / "eval_key.pem"), **CONFIGS[config]}
    real_ocr_page, real_cache = documents._ocr_page, documents.OCR_CACHE_DIR
    with _env(env):
        db._initialized = False
        llm._disabled.clear()
        if config not in ("heuristic", "replay") and not llm.available_providers():
            raise RuntimeError(f"--config {config} needs its provider configured in .env "
                               f"({', '.join(k for k in LLM_KEYS if k not in CONFIGS[config]) or 'any LLM key'})")
        if cache_in and cache_in.exists():
            rows = [json.loads(line) for line in cache_in.read_text(encoding="utf-8").splitlines() if line.strip()]
            with db.tx() as c:
                c.executemany("INSERT OR REPLACE INTO llm_cache(key,response_json,created_at) VALUES(?,?,?)",
                              [(r["key"], r["response_json"], r["created_at"]) for r in rows])
        try:
            if ocr == "perfect":
                from app.source import fixture_documents
                documents._ocr_page = _perfect_ocr(case, fixture_documents())
                documents.OCR_CACHE_DIR = work / "ocr_perfect"
                documents.OCR_CACHE_DIR.mkdir(exist_ok=True)
            t0 = time.time()
            digest_mod.run_pipeline(force=True)
            seconds = time.time() - t0
        finally:
            documents._ocr_page, documents.OCR_CACHE_DIR = real_ocr_page, real_cache
        d = digest_mod.load_digest()
        x = xray.latest()
        if dump_facts:  # what was extracted, to see why a KPI or an issue is wrong
            dump_facts.mkdir(parents=True, exist_ok=True)
            rows = db.query("SELECT fact_id, type, text, date, amount, entity, source_type, source_id, page, quote, extractor "
                            "FROM facts ORDER BY source_type, source_id, page, fact_id")
            (dump_facts / f"{case_id}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        qa = _qa(gold) if ask and llm.available_providers() else None
        result = score_case(case, gold, d, x, qa=qa, leaks=_leaks(d, gold),
                            ocr_pages=_ocr_errors(case, gold) if ocr == "real" else None)
        calls = db.query("SELECT COUNT(*) n, COALESCE(SUM(prompt_tokens + completion_tokens), 0) t FROM llm_calls WHERE ok=1")[0]
        result["llm"] = {"calls": calls["n"], "tokens": calls["t"],
                         "by_provider": {r["provider"]: r["n"] for r in db.query("SELECT provider, COUNT(*) n FROM llm_calls WHERE ok=1 GROUP BY 1")},
                         "models": sorted(r["model"] for r in db.query("SELECT DISTINCT model FROM llm_calls WHERE ok=1")),
                         "failed": db.query("SELECT COUNT(*) n FROM llm_calls WHERE ok=0")[0]["n"]}
        result["seconds"] = round(seconds, 2)
        if cache_out:
            rows = db.query("SELECT key, response_json, created_at FROM llm_cache ORDER BY key")
            cache_out.parent.mkdir(parents=True, exist_ok=True)
            known = set()
            if cache_out.exists():
                known = {json.loads(line)["key"] for line in cache_out.read_text(encoding="utf-8").splitlines() if line.strip()}
            with cache_out.open("a", encoding="utf-8") as f:
                for r in rows:
                    if r["key"] not in known:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
        db._initialized = False
    return result
