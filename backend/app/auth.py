"""Attorney accounts: sign up with email + password, log in, sign out.

ACCOUNTS=0      -> no gate (tests and quick local hacking).
otherwise (default) every attorney route needs a session token from POST /api/signup or /api/login, sent as
                `Authorization: Bearer <token>` (or `?t=<token>` for links opened in a new tab).
Always public: provider links (/api/provider/*), the firm's public key, the Clio OAuth callback, health, signup and login.
The MCP endpoint (/mcp) needs a session too, unless MCP_PUBLIC=1 or PUBLIC_DEMO=1 on the fictional demo case.
On the public demo (PUBLIC_DEMO=1, fictional case only), POST /api/demo/login signs in as the shared demo attorney.

Passwords are stored only as salted scrypt hashes. Session tokens are random; the database keeps only their SHA-256,
so a leaked backup cannot be replayed. Signing out deletes the session row, so the token stops working at once.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time

from fastapi import Request
from fastapi.responses import JSONResponse

from . import db
from .config import env

TTL = 24 * 3600  # server-side cap; the browser also forgets the token when it closes
PUBLIC_PREFIXES = ("/api/provider/", "/.well-known/", "/auth/clio/callback", "/api/login", "/api/signup", "/api/health",
                   "/api/demo/login")
DEMO_EMAIL = "demo@example.com"  # the shared demo attorney (example.com is reserved: never a real mailbox)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 8


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def enabled() -> bool:
    return env("ACCOUNTS") != "0"


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def check_hash(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(h))
    except Exception:
        return False


_DUMMY = hash_password(secrets.token_hex(8))  # login for an unknown email costs the same time as a wrong password


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


# ---------------------------------------------------------------- sessions
def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _issue(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with db.tx() as c:
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        c.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
                  (_digest(token), user_id, now, now + TTL))
    return token


def user_for(token: str | None) -> dict | None:
    if not token:
        return None
    return db.one("SELECT u.id, u.email FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash=? AND s.expires_at>=?",
                  (_digest(token), int(time.time())))


def signup(email: str, password: str) -> dict:
    email = normalize_email(email)
    if not EMAIL_RE.match(email):
        raise AuthError(400, "Enter a valid email address")
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(400, f"Password must be at least {MIN_PASSWORD} characters")
    if email == DEMO_EMAIL or db.one("SELECT id FROM users WHERE email=?", (email,)):
        raise AuthError(409, "An account with this email already exists. Sign in instead.")
    with db.tx() as c:
        uid = c.execute("INSERT INTO users(email, password_hash, created_at) VALUES(?,?,?)",
                        (email, hash_password(password), db.now_iso())).lastrowid
    _save_soon()
    return {"token": _issue(uid), "email": email}


def login(email: str, password: str) -> dict:
    email = normalize_email(email)
    row = db.one("SELECT id, password_hash FROM users WHERE email=?", (email,))
    if not check_hash(password or "", row["password_hash"] if row else _DUMMY) or not row:
        raise AuthError(401, "Wrong email or password")
    return {"token": _issue(row["id"]), "email": email}


def demo_login() -> dict:
    """A session for the shared demo attorney. Its password is random and never shown, so this one-click route is the
    only way into the account. Callers check config.public_demo() first."""
    with db.tx() as c:
        c.execute("INSERT OR IGNORE INTO users(email, password_hash, created_at) VALUES(?,?,?)",
                  (DEMO_EMAIL, hash_password(secrets.token_urlsafe(32)), db.now_iso()))
    row = db.one("SELECT id FROM users WHERE email=?", (DEMO_EMAIL,))
    return {"token": _issue(row["id"]), "email": DEMO_EMAIL}


def logout(token: str | None) -> None:
    if token:
        with db.tx() as c:
            c.execute("DELETE FROM sessions WHERE token_hash=?", (_digest(token),))


def _save_soon() -> None:
    """A new account must survive a restart on hosts with a temporary disk: back up now, not in 2 minutes."""
    import threading

    from . import persist
    if persist.enabled():
        threading.Thread(target=lambda: persist.backup(), daemon=True).start()


# ---------------------------------------------------------------- middleware
def token_from(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    return header[7:] if header.lower().startswith("bearer ") else request.query_params.get("t")


def needs_auth(path: str) -> bool:
    if not enabled() or path.startswith(PUBLIC_PREFIXES):
        return False
    if path == "/mcp" or path.startswith("/mcp/"):
        from .mcp_server import public
        return not public()
    return path.startswith("/api/") or path.startswith("/auth/")


async def middleware(request: Request, call_next):
    if request.method != "OPTIONS" and needs_auth(request.url.path):
        if not user_for(token_from(request)):
            return JSONResponse(status_code=401, content={"error": "auth", "detail": "Sign in required"})
    return await call_next(request)
