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
    ("Date of sorvice:531/2024", "2024-05-31"),  # first slash dropped; 53/1 is not a date
    ("Date of service:1231/2024", "2024-12-31"),
    ("Date ot service:11/292022", "2022-11-29"),  # second slash dropped
    ("Date of service:8/20.2023", "2023-08-20"),  # slash read as a period
    ("Date of service:8:20:2023", "2023-08-20"),
    ("Date of service:112/2024", None),  # 1/12 or 11/2: ambiguous, left undated
    ("Date of service:1/122024", "2024-01-12"),  # the slash that survived fixes the month
    ("Date of service: 2/30/2024", None),
    ("Date of service: 13/1/2024", None),
    ("Date of service: 5/31/2024 Provider", "2024-05-31"),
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


def test_local_provider_asks_for_schema_constrained_json(monkeypatch, tmp_path):
    import httpx
    from pydantic import BaseModel

    from app import db, llm

    class Out(BaseModel):
        stage: str

    sent = {}

    def fake_post(url, json=None, timeout=None, **kw):
        sent.update(url=url, body=json)
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "model": "qwen3.5-4b-q4_k_m", "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            "choices": [{"message": {"content": '{"stage": "Negotiation"}'}}]})

    for k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY"):
        monkeypatch.setenv(k, "")
    monkeypatch.setenv("LOCAL_LLM_URL", "http://127.0.0.1:8080/v1/")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'llm.db'}")
    monkeypatch.setattr(db, "_initialized", False)
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    assert llm.available_providers() == ["local"] and llm.bulk_capacity() == "full"
    assert llm.complete_json("stage", "Which stage?", Out).stage == "Negotiation"
    assert sent["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert sent["body"]["response_format"]["json_schema"]["schema"] == Out.model_json_schema()
    assert llm.usage_report()["by_model"][0]["provider"] == "local"
    monkeypatch.setattr(db, "_initialized", False)


def test_an_llm_config_without_its_provider_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_URL", "")
    with pytest.raises(RuntimeError, match="LOCAL_LLM_URL"):
        run_case("dev-02", "local", tmp_path, ocr="perfect")
