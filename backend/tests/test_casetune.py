import json

import httpx
import pytest

from app.agents import casetune, extraction
from app.llm import LLMUnavailable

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
    facts, how = extraction.casetune_facts([("document", "d1", 2, TEXT)])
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
        extraction.casetune_facts([("note", "n1", None, TEXT)])


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("CASETUNE_URL", raising=False)
    assert not casetune.enabled()
    assert casetune.parse("not json", TEXT) == []
