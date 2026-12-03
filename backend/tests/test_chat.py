"""Chat: attorney answers cite real items; provider chat sees ONLY that link's approved claims; voice limits."""

import pytest
from fastapi.testclient import TestClient

from app import chat, db, sharing
from app.main import app
from tests.test_live_updates import _digest, _setup


class _Fake:
    """Stands in for the LLM: records the prompt, returns a fixed answer."""
    def __init__(self, answer, citations):
        self.answer, self.citations, self.prompts = answer, citations, []

    def __call__(self, task, prompt, schema, images=None):
        self.prompts.append(prompt)
        return schema(answer=self.answer, citations=self.citations)


def _seed_facts():
    with db.tx() as c:
        c.execute("DELETE FROM facts")
        rows = [("f_lien", "lien", "Medicaid lien of $22,180", "note", "n1", "Medicaid lien of $22,180", "supported"),
                ("f_knee", "injury", "Left knee meniscus tear", "document", "d1", "meniscus tear", "supported"),
                ("f_bad", "lien", "Invented lien of $1,000,000", "note", "n2", "nothing", "unsupported")]
        for r in rows:
            c.execute("INSERT INTO facts(fact_id,type,text,source_type,source_id,quote,verify_status) VALUES(?,?,?,?,?,?,?)", r)


def test_attorney_chat_cites_only_real_items_and_never_sees_hidden_facts(monkeypatch):
    _seed_facts()
    fake = _Fake("The Medicaid lien is $22,180 [1]. Also [99].", ["1", "99"])
    monkeypatch.setattr(chat, "complete_json", fake)
    monkeypatch.setattr(chat, "available_providers", lambda: ["groq"])
    monkeypatch.setattr(chat, "_key_items", lambda: [])
    r = chat.attorney_chat("What is the Medicaid lien?")
    assert [c["fact_id"] for c in r["citations"]] == ["f_lien"]     # [99] does not exist -> dropped
    assert "[99]" not in r["answer"]
    assert "1,000,000" not in fake.prompts[0]                        # unsupported facts are never given to the model
    assert "Medicaid lien of $22,180" in fake.prompts[0].split("QUESTION")[0]


def test_attorney_chat_without_a_model_returns_matching_verified_facts(monkeypatch):
    _seed_facts()
    monkeypatch.setattr(chat, "available_providers", lambda: [])
    monkeypatch.setattr(chat, "_key_items", lambda: [])
    r = chat.attorney_chat("What is the Medicaid lien?")
    assert r["extractive"] and r["citations"][0]["fact_id"] == "f_lien" and "[1]" in r["answer"]
    assert "1,000,000" not in r["answer"]  # unsupported facts are never shown


def test_attorney_chat_still_answers_when_every_model_refuses(monkeypatch):
    _seed_facts()

    def refuse(*args, **kwargs):  # a revoked key or a spent free tier
        raise chat.LLMUnavailable("All providers failed for 'chat': groq: 401")

    monkeypatch.setattr(chat, "complete_json", refuse)
    monkeypatch.setattr(chat, "available_providers", lambda: ["groq"])
    monkeypatch.setattr(chat, "_key_items", lambda: [])
    r = chat.attorney_chat("What is the Medicaid lien?")
    assert r["answer"].startswith("The AI model isn't answering right now")
    assert "f_lien" in [c["fact_id"] for c in r["citations"]] and r["extractive"]


def test_provider_chat_prompt_holds_only_this_links_approved_claims(monkeypatch):
    _setup()
    d = _digest()
    tok = sharing.create_link(d, "p1", ["status", "need_t1"])["token"]
    fake = _Fake("The firm needs records batch t1 [2].", ["2"])
    monkeypatch.setattr(chat, "complete_json", fake)
    monkeypatch.setattr(chat, "available_providers", lambda: ["groq"])
    r = chat.provider_chat(tok, "What do you need from us? Also, what is the case worth?")
    prompt = fake.prompts[0].split("CONVERSATION SO FAR")[0]
    assert "Records batch t1" in prompt
    assert "500,000" not in prompt and "Current stage" not in prompt   # strategy and unapproved items never reach the model
    assert r["citations"] and r["citations"][0]["claim_id"].startswith(tok[:8])
    sharing.revoke(tok)
    assert chat.provider_chat(tok, "hello")["error"] == "inactive"
    assert chat.provider_chat("nope", "hello")["error"] == "not_found"


def test_chat_routes_respect_the_account_gate(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    assert c.post("/api/chat", json={"question": "hi"}).status_code == 401
    assert c.post("/api/chat/transcribe", content=b"x", headers={"Content-Type": "audio/webm"}).status_code == 401
    assert c.post("/api/provider/no-such/chat", json={"question": "hi"}).status_code == 404       # public, but link must exist
    assert c.post("/api/provider/no-such/transcribe", content=b"x", headers={"Content-Type": "audio/webm"}).status_code == 404


def test_transcribe_limits(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "x")
    with pytest.raises(ValueError):
        chat.transcribe(b"", "audio/webm")
    with pytest.raises(OverflowError):
        chat.transcribe(b"0" * (chat.MAX_AUDIO_BYTES + 1), "audio/webm")
    monkeypatch.setenv("GROQ_API_KEY", "")
    with pytest.raises(LookupError):
        chat.transcribe(b"abc", "audio/webm")


def test_docker_image_pins_the_same_embedding_model_revision():
    from pathlib import Path

    from app.embed import REVISION

    dockerfile = (Path(__file__).resolve().parents[2] / "Dockerfile").read_text()
    assert f"ARG EMBED_REVISION={REVISION}" in dockerfile


def test_retrieval_falls_back_to_word_overlap_without_the_model(monkeypatch, tmp_path):
    from app import chat

    monkeypatch.setenv("CHAT_RETRIEVAL", "hybrid")
    monkeypatch.setenv("EMBED_MODEL_DIR", str(tmp_path / "missing"))
    assert chat.retrieval_method() == "lexical"
    items = [{"text": "Lien of $3,690.37", "type": "lien", "entity": "Cobaltcare", "quote": "", "date": None, "verify_status": "supported"},
             {"text": "MRI of the right shoulder", "type": "treatment", "entity": None, "quote": "", "date": None, "verify_status": "supported"}]
    assert chat.rank(items, "How much is the lien?", 1, "hybrid")[0]["type"] == "lien"


def test_browser_ranking_fixture_is_current():
    """The static demo ranks chat items in the browser (frontend/src/lib/demo.ts), tested against these results."""
    import importlib.util
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("make_chat_rank_fixture", root / "scripts" / "make_chat_rank_fixture.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fx = json.loads(mod.OUT.read_text())
    assert mod.ranked(fx["items"], [c["query"] for c in fx["cases"]]) == fx["cases"], "run: python scripts/make_chat_rank_fixture.py"
