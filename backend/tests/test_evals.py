"""Evaluation harness, and the fixes it led to (each found on the dev split)."""
import re

import pytest

from app.agents.extraction import _date_of_service
from app.agents.kpi import provider_bills
from app.agents.stage import EVIDENCE_RX
from evals.runner import run_case
from evals.score import answer_ok, fact_found


def test_stage_patterns_do_not_fire_inside_ordinary_words():
    rx = dict(EVIDENCE_RX)
    assert not re.search(rx["Litigation"], "She could not take time off work for treatment.", re.I)  # "IME" in "time"
    assert not re.search(rx["Litigation"], "Chief complaint: neck pain.", re.I)
    assert not re.search(rx["Negotiation"], "ER encounter for neck pain.", re.I)
    assert re.search(rx["Litigation"], "Defense scheduled an IME for March.", re.I)
    assert re.search(rx["Litigation"], "Summons and complaint filed.", re.I)
    assert re.search(rx["Negotiation"], "We countered at $40,000.", re.I)


@pytest.mark.parametrize("text,want", [
    ("Date of service: 3/1/2025", "2025-03-01"),
    ("Dateof service:2/25/2026", "2026-02-25"),
    ("Date olsevice:5/11/2023", "2023-05-11"),  # fax OCR
    ("DOB: 4/2/1990", None),
])
def test_date_of_service(text, want):
    assert _date_of_service(text) == want


def _lien(fid, amount, source_type, senders=None):
    return {"fact_id": fid, "type": "lien", "amount": amount, "entity": "Cobaltcare Health Plan", "source_type": source_type,
            "source_id": fid, "page": None, "quote": "q", "date": "2026-01-01", "senders": senders}


def test_lien_holder_statement_outranks_a_larger_figure_in_a_note():
    facts = [_lien("a", 3690.37, "communication", ["Cobaltcare Health Plan"]), _lien("b", 3960.37, "note")]
    (lien,) = provider_bills(facts)
    assert lien["amount"] == 3690.37 and lien["basis"] == "Amount stated by the payee"
    (lien,) = provider_bills(list(reversed(facts)))
    assert lien["amount"] == 3690.37


def test_without_a_payee_statement_the_largest_amount_is_kept():
    (lien,) = provider_bills([_lien("a", 100.0, "note"), _lien("b", 250.0, "communication", ["Dana Whitlock"])])
    assert lien["amount"] == 250.0


def test_scoring_helpers():
    assert answer_ok("The incident happened on March 3, 2026.", [["March 3, 2026", "2026-03-03"]])
    assert not answer_ok("It was in March.", [["March 3, 2026", "2026-03-03"]])
    gold = {"refs": [{"source_type": "note", "source_id": "note-1", "page": None, "quote": "Client denies any prior injuries to her back."}]}
    hit = [{"source_type": "note", "source_id": "note-1", "page": None, "quote": "Client denies any prior injuries to her back"}]
    assert fact_found(gold, hit)
    assert not fact_found(gold, [{**hit[0], "source_id": "note-2"}])


def test_replay_mode_never_calls_a_provider(monkeypatch):
    from app import llm
    from pydantic import BaseModel

    class Out(BaseModel):
        x: int

    monkeypatch.setenv("LLM_REPLAY_ONLY", "1")
    assert llm.available_providers() == ["replay"]
    with pytest.raises(llm.LLMUnavailable):
        llm.complete_json("stage", "a prompt nobody recorded", Out)


def test_eval_run_on_a_dev_case(tmp_path):
    r = run_case("dev-02", "heuristic", tmp_path, ocr="perfect")
    assert all(g["found"] for g in r["issues"]["gold"].values())
    assert r["issues"]["unplanned"] == []
    assert r["stage"]["ok"] and r["incident_date"] and all(r["kpis"].values())
    assert r["leakage"]["items"] == []
    assert r["facts"]["found"] >= 0.85 * r["facts"]["gold"]
