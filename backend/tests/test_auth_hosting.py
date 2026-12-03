"""Attorney accounts (sign up, sign in, sign out), and a signing key that survives restarts."""
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import auth, db, signing
from app.main import app


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_gate_off_when_accounts_disabled(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "0")
    c = TestClient(app)
    assert c.get("/api/health").json()["gate"] is False
    assert c.get("/api/status").status_code == 200


def test_signup_then_login_later_with_same_email_and_password(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    assert c.get("/api/health").json()["gate"] is True
    r = c.post("/api/signup", json={"email": "  Ana@Firm.com ", "password": "correct-horse"})
    assert r.status_code == 200 and r.json()["email"] == "ana@firm.com"
    assert c.get("/api/status", headers=_auth(r.json()["token"])).status_code == 200
    # a later visit: sign in with the same credentials (email is case-insensitive)
    r2 = c.post("/api/login", json={"email": "ANA@firm.com", "password": "correct-horse"})
    assert r2.status_code == 200 and r2.json()["token"] != r.json()["token"]
    assert c.get("/api/me", headers=_auth(r2.json()["token"])).json()["email"] == "ana@firm.com"
    # the password is never stored in clear text
    row = db.one("SELECT password_hash FROM users WHERE email='ana@firm.com'")
    assert row["password_hash"].startswith("scrypt$") and "correct-horse" not in row["password_hash"]


def test_signup_validation_and_duplicates(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    assert c.post("/api/signup", json={"email": "not-an-email", "password": "longenough"}).status_code == 400
    assert c.post("/api/signup", json={"email": "bo@firm.com", "password": "short"}).status_code == 400
    assert c.post("/api/signup", json={"email": "bo@firm.com", "password": "longenough"}).status_code == 200
    assert c.post("/api/signup", json={"email": "BO@firm.com", "password": "other-pass-1"}).status_code == 409


def test_wrong_password_and_unknown_email_get_the_same_answer(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    c.post("/api/signup", json={"email": "cy@firm.com", "password": "right-pass-1"})
    a = c.post("/api/login", json={"email": "cy@firm.com", "password": "wrong-pass-1"})
    b = c.post("/api/login", json={"email": "nobody@firm.com", "password": "wrong-pass-1"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_sign_out_kills_the_token_immediately(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    tok = c.post("/api/signup", json={"email": "di@firm.com", "password": "sign-out-test"}).json()["token"]
    assert c.get("/api/status", headers=_auth(tok)).status_code == 200
    assert c.post("/api/logout", headers=_auth(tok)).status_code == 200
    assert c.get("/api/status", headers=_auth(tok)).status_code == 401
    assert c.get("/api/me", headers=_auth(tok)).status_code == 401


def test_gate_protects_attorney_routes_but_not_provider_links(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    for path in ("/api/status", "/api/digest", "/api/share/links", "/api/attorney/xray", "/api/usage"):
        assert c.get(path).status_code == 401, path
    assert c.post("/api/sync").status_code == 401
    assert c.get("/api/status", headers=_auth("made-up-token")).status_code == 401
    tok = c.post("/api/signup", json={"email": "ed@firm.com", "password": "gate-test-pass"}).json()["token"]
    assert c.get(f"/api/status?t={tok}").status_code == 200          # links opened in a new tab
    assert c.get("/api/provider/no-such-token").status_code == 404   # public route: reaches the app, not the gate
    assert c.get("/.well-known/firm-key").status_code == 200
    assert c.get("/api/health").status_code == 200


def test_expired_sessions_are_rejected_and_only_hashes_are_stored(monkeypatch):
    monkeypatch.setenv("ACCOUNTS", "1")
    c = TestClient(app)
    tok = c.post("/api/signup", json={"email": "fy@firm.com", "password": "expiry-test-1"}).json()["token"]
    assert db.one("SELECT 1 AS x FROM sessions WHERE token_hash=?", (tok,)) is None   # raw token never stored
    with db.tx() as conn:
        conn.execute("UPDATE sessions SET expires_at=1")
    assert auth.user_for(tok) is None
    assert c.get("/api/status", headers=_auth(tok)).status_code == 401


def test_signing_key_from_secret_is_stable(monkeypatch):
    pem = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()).decode()
    monkeypatch.setenv("FIRM_SIGNING_KEY_PEM", pem.replace("\n", "\\n"))  # as pasted into a host's secret field
    monkeypatch.setattr(signing, "_key", None)
    k1 = signing.public_key_b64()
    monkeypatch.setattr(signing, "_key", None)                        # "restart"
    assert signing.public_key_b64() == k1
    s = signing.sign_claim("Current stage: Litigation.", "X", "ab" * 32, "2030-01-01T00:00:00+00:00")
    assert signing.verify(s["payload"], s["signature"], k1)
    monkeypatch.setattr(signing, "_key", None)


def test_chat_is_rate_limited_per_client(monkeypatch):
    from fastapi.testclient import TestClient

    from app import ratelimit
    from app.main import app

    ratelimit.reset()
    c = TestClient(app)
    codes = [c.post("/api/provider/no-such/chat", json={"question": "hi"}).status_code for _ in range(11)]
    assert codes[:10] == [404] * 10 and codes[10] == 429
    r = c.post("/api/provider/no-such/chat", json={"question": "hi"})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0 and ratelimit.blocked["chat"] == 2
    assert c.get("/api/health").status_code == 200  # other endpoints are not limited
    monkeypatch.setenv("RATE_LIMITS", "0")
    assert c.post("/api/provider/no-such/chat", json={"question": "hi"}).status_code == 404
    ratelimit.reset()


def test_rate_limit_windows():
    from app import ratelimit

    ratelimit.reset()
    limits = [(2, 60), (3, 3600)]
    assert ratelimit.check("t", limits, "a", now=0) == 0
    assert ratelimit.check("t", limits, "a", now=1) == 0
    assert ratelimit.check("t", limits, "a", now=2) == 58  # per-minute limit: the first hit leaves the window at 60
    assert ratelimit.check("t", limits, "b", now=2) == 0  # another client is not affected
    assert ratelimit.check("t", limits, "a", now=61) == 0
    assert ratelimit.check("t", limits, "a", now=62) == 3600 - 62  # per-hour limit
    ratelimit.reset()


def test_proxy_address_is_used_only_when_trusted(monkeypatch):
    from starlette.requests import Request

    from app import ratelimit

    req = Request({"type": "http", "headers": [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9")], "client": ("10.0.0.1", 1)})
    assert ratelimit.client_of(req) == "10.0.0.1"
    monkeypatch.setenv("TRUST_PROXY", "1")
    assert ratelimit.client_of(req) == "203.0.113.9"  # the proxy's own entry, not one the client wrote


def test_on_render_visitors_are_told_apart_by_default(monkeypatch):
    from starlette.requests import Request

    from app import ratelimit

    req = Request({"type": "http", "headers": [(b"x-forwarded-for", b"203.0.113.9")], "client": ("10.0.0.1", 1)})
    monkeypatch.delenv("TRUST_PROXY", raising=False)
    monkeypatch.setenv("RENDER", "true")
    assert ratelimit.client_of(req) == "203.0.113.9"  # not one shared bucket for everyone behind Render's proxy
    monkeypatch.setenv("TRUST_PROXY", "0")
    assert ratelimit.client_of(req) == "10.0.0.1"
