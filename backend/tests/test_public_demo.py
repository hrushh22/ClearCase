"""The public demo server: one-click sign-in, what a visitor may not do there, and the demo case built ahead of time."""
import pytest
from fastapi.testclient import TestClient

from app import auth, config, db, digest, mcp_server, persist, prebuilt
from app.main import app


@pytest.fixture
def public_demo(monkeypatch):
    monkeypatch.setenv("CLIO_SOURCE", "fixture")
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    monkeypatch.setenv("ACCOUNTS", "1")
    return TestClient(app)


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.mark.parametrize(("source", "flag", "expected"), [("fixture", "1", True), ("fixture", "0", False), ("fixture", "", False),
                                                          ("live", "1", False), ("mirror", "1", False)])
def test_public_demo_only_on_the_fictional_case(source, flag, expected, monkeypatch):
    monkeypatch.setenv("CLIO_SOURCE", source)
    monkeypatch.setenv("PUBLIC_DEMO", flag)
    assert config.public_demo() is expected
    assert mcp_server.public() is expected  # the MCP endpoint opens with it


def test_demo_sign_in_is_one_click_and_only_on_the_public_demo(public_demo, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    h = public_demo.get("/api/health").json()
    assert h["gate"] is True and h["demo"] is True
    assert h["voice"] is False  # visitors' browsers transcribe speech themselves
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    assert public_demo.get("/api/health").json()["voice"] is True
    r = public_demo.post("/api/demo/login")
    assert r.status_code == 200 and r.json()["email"] == auth.DEMO_EMAIL
    assert public_demo.get("/api/status", headers=_auth(r.json()["token"])).status_code == 200
    again = public_demo.post("/api/demo/login").json()
    assert again["token"] != r.json()["token"]  # a session each, one shared account
    assert db.one("SELECT count(*) n FROM users WHERE email=?", (auth.DEMO_EMAIL,))["n"] == 1
    # nobody can claim the demo account with a password of their own
    assert public_demo.post("/api/signup", json={"email": auth.DEMO_EMAIL, "password": "mine-now-123"}).status_code == 409
    assert public_demo.post("/api/login", json={"email": auth.DEMO_EMAIL, "password": ""}).status_code == 401

    monkeypatch.setenv("CLIO_SOURCE", "live")  # a firm's real data: no demo door
    assert public_demo.get("/api/health").json()["demo"] is False
    assert public_demo.post("/api/demo/login").status_code == 404


def test_visitors_cannot_rebuild_the_shared_demo_or_leave_an_email(public_demo, monkeypatch):
    started = []
    monkeypatch.setattr(digest, "run_in_background", lambda force=False: started.append(force))
    tok = public_demo.post("/api/demo/login").json()["token"]
    for path in ("/api/sync?force=true", "/api/attorney/xray/stress-test?force=true", "/api/attorney/xray/rebuild"):
        r = public_demo.post(path, headers=_auth(tok))
        assert r.status_code == 403 and "public demo" in r.json()["detail"], path
    assert public_demo.post("/api/sync", headers=_auth(tok)).status_code == 200  # a plain sync reuses the cached case
    assert started == [False]
    r = public_demo.post("/api/provider/any-token/subscribe", json={"email": "visitor@example.org"})
    assert r.status_code == 403
    assert not db.one("SELECT 1 FROM change_events WHERE summary LIKE '%visitor@example.org%'")


def test_demo_case_shows_a_fictional_firm_and_is_never_backed_up(monkeypatch):
    monkeypatch.setenv("FIRM_NAME", "Real Firm LLP")
    monkeypatch.setenv("HF_TOKEN", "hf_x")
    monkeypatch.setenv("PERSIST_DATASET", "someone/clearcase-state")
    monkeypatch.setenv("CLIO_SOURCE", "fixture")
    assert config.firm_name() == config.DEMO_FIRM
    assert not persist.enabled() and persist.restore() == "off" and persist.backup() == "off"
    monkeypatch.setenv("CLIO_SOURCE", "live")
    assert config.firm_name() == "Real Firm LLP"
    assert persist.enabled()


def test_prebuilt_demo_case_installs_on_a_fresh_server(tmp_path, monkeypatch):
    import app.documents as documents
    import app.source as source

    # build() sets these in os.environ; registering them here restores them after the test
    for k in ("CLIO_SOURCE", "DATABASE_URL", "PUBLIC_DEMO", "SIGNING_KEY_PATH", "HF_TOKEN", "PERSIST_DATASET", *prebuilt.MODEL_KEYS):
        monkeypatch.setenv(k, config.env(k))
    monkeypatch.setenv("FIXTURE_CASE", "demo")
    monkeypatch.setattr(db, "_initialized", False)
    monkeypatch.setattr(source, "DATA_DIR", tmp_path)
    monkeypatch.setattr(documents, "OCR_CACHE_DIR", tmp_path)
    monkeypatch.setattr(documents, "_ocr_page", lambda page: (page.get_text(), []))  # text layer instead of OCR

    info = prebuilt.build(tmp_path / "pb")
    assert info["case"] == "demo" and info["facts"] > 50 and info["digest"]
    assert not (tmp_path / "pb" / "unused.pem").exists() and not list(tmp_path.rglob("*.pem"))  # no private key in the image
    built_digest = digest.load_digest()

    monkeypatch.setenv("PREBUILT_DIR", str(tmp_path / "pb"))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/server/clearcase.db")
    monkeypatch.setattr(db, "_initialized", False)
    assert prebuilt.install().startswith("database installed")
    assert digest.load_digest()["content_hash"] == built_digest["content_hash"]
    again = prebuilt.install()  # a restart keeps what the server has (and reloads embeddings when there is a model)
    assert "database installed" not in again and again in ("database already present", f"{info['embeddings']} embeddings loaded")

    monkeypatch.setenv("FIXTURE_CASE", "dev-01")
    assert prebuilt.install() == "skipped: built from another case"
    monkeypatch.setenv("CLIO_SOURCE", "live")
    assert prebuilt.install() == "off"
    db._initialized = False
