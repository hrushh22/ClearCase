import json

import httpx
import pytest

from app.agents import casetune, extraction, stage
from app.agents.kpi import provider_bills
from app.llm import LLMUnavailable
from app.xray import contradictions, gaps
from evals import oracle

TEXT = "Our claim no. HM-22-104.\nBI limit $50,000 per person."


def reply(items):
    request = httpx.Request("POST", "http://model/v1/chat/completions")
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(items)}}]}, request=request)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("CASETUNE_URL", "http://model/v1/")
    sent = {}

    def post(url, json=None, timeout=None):
        sent.update(url=url, body=json)
        return reply([
            {"field": "policy_limit", "value": "50000.00", "quote": "BI limit $50,000 per person."},
            {"field": "claim_number", "value": "HM-22-104", "quote": "claim no. HM-22-104"},
            {"field": "policy_limit", "value": "1", "quote": "not in the source"},
            {"field": "made_up", "value": "x", "quote": "BI limit"},
        ])

    monkeypatch.setattr(httpx, "post", post)
    return sent


def test_only_quoted_known_fields_become_facts(server):
    facts, how = extraction.casetune_facts([("document", "d1", 2, TEXT, None)])
    assert how == "casetune" and server["url"] == "http://model/v1/chat/completions"
    assert [(f.type, f.text, f.amount) for f in facts] == [
        ("coverage", "Per-person policy limit: $50,000.00", 50000.0), ("coverage", "Claim number: HM-22-104", None)]
    assert all(f.page == 2 and f.source_id == "d1" for f in facts)
    assert "source_id: d1\npage: 2\nkind: document" in server["body"]["messages"][1]["content"]


def test_unreachable_server_falls_back(monkeypatch):
    monkeypatch.setenv("CASETUNE_URL", "http://model/v1")

    def post(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(LLMUnavailable):
        extraction.casetune_facts([("note", "n1", None, TEXT, "2026-01-05")])


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("CASETUNE_URL", raising=False)
    assert not casetune.enabled()
    assert casetune.parse("not json", TEXT) == []


LIENS = ("Lumenshield Health asserted a lien at $3,621.45. Later, Cobaltcare Health Plan asserted a lien of $2,987.22.")


def item(field, value, quote):
    return {"field": field, "value": value, "quote": quote}


def facts_of(items, text, source_type="communication", date="2026-02-01", page=None):
    """The ClearCase facts for CaseTune's answers about one source, as dicts the way the rest of the app reads them."""
    parsed = casetune.parse(json.dumps(items), text)
    facts = [dict(f, fact_id=f"f{i}") for i, f in enumerate(casetune.to_facts(parsed, source_type, "s1", page, text))]
    for f in facts:
        f["date"] = f["date"] or (date if source_type in ("note", "communication") else None)
    return facts


def test_lien_name_and_amount_become_one_fact():
    text = "Lumenshield Health lien asserted at $3,621.45 for claims paid."
    facts = facts_of([item("lienholder_name", "Lumenshield Health", "Lumenshield Health lien"),
                      item("lien_amount", "3621.45", "lien asserted at $3,621.45")], text)
    (lien,) = [f for f in facts if f["type"] == "lien" and f["amount"]]
    assert lien["entity"] == "Lumenshield Health" and lien["amount"] == 3621.45
    (bill,) = provider_bills(facts)
    assert (bill["name"], bill["amount"], bill["kind"]) == ("Lumenshield Health", 3621.45, "lien")


def test_two_liens_in_one_source_pair_by_position():
    answers = [item("lien_amount", "2987.22", "lien of $2,987.22"), item("lienholder_name", "Cobaltcare Health Plan", "Cobaltcare Health Plan asserted"),
               item("lienholder_name", "Lumenshield Health", "Lumenshield Health asserted"), item("lien_amount", "3621.45", "lien at $3,621.45")]
    facts = facts_of(answers, LIENS)
    paired = {(f["entity"], f["amount"]) for f in facts if f["type"] == "lien" and f["amount"]}
    assert paired == {("Lumenshield Health", 3621.45), ("Cobaltcare Health Plan", 2987.22)}
    assert {(b["name"], b["amount"]) for b in provider_bills(facts)} == paired


def test_a_lien_amount_with_no_name_stays_without_entity():
    facts = facts_of([item("lien_amount", "100.00", "lien of $100.00")], "A lien of $100.00 was noted.")
    assert [(f["entity"], f["amount"]) for f in facts] == [(None, 100.0)]
    assert provider_bills(facts) == []


def test_billed_amount_takes_its_provider_and_can_conflict_with_clio():
    text = "Ivybrook Orthopedic Associates, 6 visits: $13,401.85"
    facts = facts_of([item("provider_name", "Ivybrook Orthopedic Associates", "Ivybrook Orthopedic Associates"),
                      item("billed_amount", "13401.85", "6 visits: $13,401.85")], text, source_type="note")
    (bill,) = [f for f in facts if f["type"] == "bill"]
    assert (bill["entity"], bill["amount"]) == ("Ivybrook Orthopedic Associates", 13401.85)
    clio = {"fact_id": "x", "type": "bill", "amount": 20353.8, "entity": "Ivybrook Orthopedic Associates", "source_type": "expense",
            "source_id": "exp-3", "page": None, "quote": "Expense $20,353.80", "date": "2025-04-10", "text": "Ivybrook charges"}
    (issue,) = contradictions.amount_conflicts([clio] + facts)
    assert issue["kind"] == "amount"


def test_offer_and_demand_take_the_date_of_their_note_and_reach_the_stage():
    facts, _ = extraction_facts([item("offer_amount", "11000.00", "initial offer of $11,000")], "Insurer made an initial offer of $11,000.")
    assert [(f.type, f.date) for f in facts] == [("offer", "2026-09-22")]
    assert stage.classify([f.model_dump() for f in facts], None, None)["stage"] == "Negotiation"


def test_diagnosis_on_a_document_page_takes_the_pages_date_of_service():
    text = "Patient: A    Date of service: 3/1/2025\nDiagnosis: left knee medial meniscus tear (S83.242A)"
    facts, _ = extraction_facts([item("diagnosis", "left knee medial meniscus tear", "Diagnosis: left knee medial meniscus tear")], text,
                                source_type="document", date=None)
    assert [(f.type, f.date) for f in facts] == [("injury", "2025-03-01")]


def test_a_date_the_model_read_is_kept():
    facts, _ = extraction_facts([item("service_date", "2025-04-03", "on 4/3/2025")], "Surgery on 4/3/2025 went well.", source_type="note")
    assert facts[0].date == "2025-04-03"


def test_old_plan_in_a_late_bundle_is_matched_by_the_later_operation():
    plan, _ = extraction_facts([item("recommended_procedure", "left knee arthroscopy", "recommend left knee arthroscopy")],
                               "Date of service: 6/27/2026\nPlan: recommend left knee arthroscopy.", source_type="document", date=None)
    done, _ = extraction_facts([item("performed_procedure", "left knee arthroscopy", "underwent the left knee arthroscopy")],
                               "She underwent the left knee arthroscopy.", source_type="note", date="2026-08-03")
    rows = [dict(f.model_dump(), known_at="2026-11-24" if f.source_type == "document" else "2026-08-03", fact_id=f.fact_id + str(i))
            for i, f in enumerate(plan + done)]
    assert gaps.pending_procedures(rows) == []
    assert len(gaps.pending_procedures(rows[:1])) == 1


def extraction_facts(items, text, source_type="communication", date="2026-09-22"):
    """extraction.casetune_facts with a model that answers `items`."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CASETUNE_URL", "http://model/v1")
        mp.setattr(casetune, "complete", lambda *args: json.dumps(items))
        return extraction.casetune_facts([(source_type, "s1", 1 if source_type == "document" else None, text, date)])


@pytest.mark.parametrize("case_id", ["test-01", "test-05"])
def test_gold_answers_through_the_mapping_reach_the_rules_level(case_id, tmp_path):
    """A CaseTune that answers exactly what the gold file says: liens, stage and the issues that fit CaseTune's fields are all found."""
    result = oracle.run([case_id], tmp_path)[case_id]
    assert all(result["kpis"].values()) and result["stage"]["ok"]
    assert result["issues"]["unplanned"] == []
    assert all(g["found"] for g in result["issues"]["gold"].values())
