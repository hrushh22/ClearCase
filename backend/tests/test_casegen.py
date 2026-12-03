"""The synthetic case generator: committed cases are current, valid, and the planted issues are detectable."""
import json
from collections import Counter
from datetime import date
from pathlib import Path

import pymupdf
import pytest

from casegen import ANCHOR_DATE, CASES_DIR
from casegen.check import _matches, heuristic_report, validate
from casegen.profiles import BY_ID, PLANTS, PROFILES
from casegen.render import ensure_rendered
from casegen.story import build_case

IDS = [p.case_id for p in PROFILES]


def _load(case_id):
    d = CASES_DIR / case_id
    return json.loads((d / "case.json").read_text()), json.loads((d / "gold.json").read_text())


@pytest.mark.parametrize("case_id", IDS)
def test_committed_case_matches_generator(case_id):
    """Regenerating gives exactly the committed files (run `python -m casegen build` after changing the generator)."""
    out = json.loads(json.dumps(build_case(BY_ID[case_id], date.fromisoformat(ANCHOR_DATE)), ensure_ascii=False))
    case, gold = _load(case_id)
    assert out["case"] == case
    assert out["gold"] == gold


@pytest.mark.parametrize("case_id", IDS)
def test_case_is_valid_and_explicit_plants_are_found(case_id):
    case, gold = _load(case_id)
    assert validate(case, gold) == []
    r = heuristic_report(case, gold)
    explicit = {x["id"] for x in gold["contradictions"] + gold["gaps"] if x["difficulty"] == "explicit"}
    missed = [m for k in ("contradictions", "gaps") for m in r[k]["missed"]]
    assert not set(missed) & explicit, missed
    assert r["contradictions"]["unplanned"] == [] and r["gaps"]["unplanned"] == []
    assert all(v["ok"] for v in r["kpis"].values()), r["kpis"]
    assert r["incident_date"]["ok"]


def test_plants_are_balanced_across_splits():
    for split in ("dev", "test", "holdout"):
        cases = [p for p in PROFILES if p.split == split]
        counts = Counter(x for p in cases for x in p.plants)
        assert all(counts[k] >= 2 for k in PLANTS), (split, counts)
        assert any(not p.plants for p in cases), f"{split} needs a case with no plants"


def test_names_are_fictional_and_contacts_unreachable():
    for case_id in IDS:
        case, _ = _load(case_id)
        for c in case["bundle"]["contacts"]:
            if c["email"]:
                assert c["email"].endswith((".example.com", ".example.org", "@example.net")), c["email"]
            if c["phone"]:
                assert c["phone"].startswith("(555) 01"), c["phone"]


def test_rendering_is_deterministic_and_scans_have_no_text_layer(tmp_path):
    case, gold = _load("demo")
    a = ensure_rendered(case, tmp_path / "a")
    b = ensure_rendered(case, tmp_path / "b")
    assert [d["sha256"] for d in a] == [d["sha256"] for d in b]
    for spec, doc in zip(case["documents"], a, strict=True):
        pdf = pymupdf.open(doc["local_path"])
        assert pdf.page_count == len(spec["pages"])
        for page, ps in zip(pdf, spec["pages"], strict=True):
            text = page.get_text().strip()
            assert (len(text) == 0) if ps["scan"] else (len(text) >= 60), (doc["name"], ps["scan"])


def test_ocr_reads_an_office_scan(tmp_path, monkeypatch):
    from rapidfuzz.distance import Levenshtein

    import app.documents as documents

    monkeypatch.setattr(documents, "OCR_CACHE_DIR", tmp_path)
    case, gold = _load("demo")
    docs = ensure_rendered(case, tmp_path / "pdf")
    doc = next(d for d in docs if d["name"].startswith("Police Report"))
    truth = gold["ocr_truth"][doc["id"]]["1"]
    pages = documents.extract_pages(Path(doc["local_path"]), doc["sha256"])
    assert pages[0]["method"] == "ocr"
    a, b = documents.norm_compact(truth), documents.norm_compact(pages[0]["text"])
    assert Levenshtein.distance(a, b) / len(a) < 0.02


def test_fixture_source_runs_the_whole_pipeline(tmp_path, monkeypatch):
    """CLIO_SOURCE=fixture: sync, OCR, heuristic extraction, verifier, digest and X-Ray on a dev case."""
    import app.db as db
    import app.documents as documents
    import app.source as source
    from app import digest
    from app.xray import service as xray

    monkeypatch.setenv("CLIO_SOURCE", "fixture")
    monkeypatch.setenv("FIXTURE_CASE", "dev-02")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/pipeline.db")
    monkeypatch.setattr(db, "_initialized", False)
    monkeypatch.setattr(source, "DATA_DIR", tmp_path)
    monkeypatch.setattr(documents, "OCR_CACHE_DIR", tmp_path)
    case, gold = _load("dev-02")

    res = digest.run_pipeline(force=True)
    assert res["status"] == "built"
    d = digest.load_digest()
    assert d["source"]["kind"] == "fixture"
    assert d["snapshot"]["incident"]["date"] == gold["incident_date"]
    assert d["kpis"]["case_value"]["value"] == gold["money"]["case_value"]
    assert d["kpis"]["coverage"]["value"] == gold["money"]["coverage_per_person"]
    assert len(d["documents"]) == len(case["documents"])
    assert sum(doc["scanned_pages"] for doc in d["documents"]) == sum(1 for doc in case["documents"] for p in doc["pages"] if p["scan"])

    x = xray.latest()
    by_id = {f["fact_id"]: f for f in d["facts"]}
    for item in gold["contradictions"] + gold["gaps"]:
        if item["difficulty"] == "explicit":
            assert any(_matches(item, i, by_id) for i in x["issues"]), item["id"]
