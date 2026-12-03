"""ClearCase API. Run: uvicorn app.main:app --reload --port 8000 (from backend/)."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import clio_auth, db, digest, health as health_report, mcp_server, sharing, telemetry
from .agents import code_agents
from .agents.share_policy import propose, provider_contacts
from .config import DEMO_LOCKED, ROOT, ConfigError, clio_source, env, firm_name, public_demo
from .documents import find_page_for_quote
from .llm import available_providers, usage_report
from .signing import public_key_b64
from .version import VERSION
from .scenario import ordered_liens as _ordered_liens, provider_waterfall
from .waterfall import DEFAULT_FEE_PCT, Lien, WaterfallInput, breakeven_gross, compute

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _startup()
    async with mcp_server.http_lifespan():
        yield
    telemetry.flush()


# FastAPI's own tracing records the raw path and query string, where provider links and session tokens
# travel; telemetry.middleware names request spans by route template instead.
app = FastAPI(title="ClearCase", version=VERSION, lifespan=_lifespan,
              telemetry={"tracing": False, "operation_spans": False, "metrics": False, "logs": False})
from . import auth  # noqa: E402  (attorney accounts; off when ACCOUNTS=0)

app.middleware("http")(auth.middleware)
from .xray.routes import router as xray_router  # noqa: E402  (attorney-only Case X-Ray)

app.include_router(xray_router)
from . import ratelimit  # noqa: E402

app.middleware("http")(ratelimit.middleware)  # outside the auth check, so password attempts are limited too
# CORS is added after the auth middleware so it wraps it: a 401 still carries CORS headers for the Pages frontend
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.middleware("http")(telemetry.middleware)  # outermost: request spans include auth, rate limits and CORS
app.router.routes.extend(mcp_server.http_routes())  # POST /mcp: read-only MCP tools, same sign-in as the API


class CredentialsIn(BaseModel):
    email: str = ""
    password: str = ""


def _account(fn, inp: CredentialsIn):
    if not auth.enabled():
        return {"token": None, "email": None, "gate": False}
    try:
        return {**fn(inp.email, inp.password), "gate": True}
    except auth.AuthError as e:
        raise HTTPException(e.status, e.detail) from e


@app.post("/api/signup")
def signup(inp: CredentialsIn):
    return _account(auth.signup, inp)


@app.post("/api/login")
def login(inp: CredentialsIn):
    return _account(auth.login, inp)


@app.post("/api/demo/login")
def demo_login():
    """One click into the public demo, as the shared demo attorney (PUBLIC_DEMO=1 on the fictional case only)."""
    if not public_demo():
        raise HTTPException(404, "Not found")
    if not auth.enabled():
        return {"token": None, "email": None, "gate": False}
    return {**auth.demo_login(), "gate": True}


@app.post("/api/logout")
def logout(request: Request):
    auth.logout(auth.token_from(request))
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    u = auth.user_for(auth.token_from(request))
    return {"email": u["email"] if u else None}


def _startup():
    from . import persist, prebuilt
    print("prebuilt:", prebuilt.install())
    print("persist:", persist.restore())
    persist.start_background()
    if env("AUTO_SYNC_ON_START") == "1" and not digest.load_digest():
        digest.run_in_background()  # first boot in the cloud: build the digest from Clio


@app.get("/api/health")
def health():
    # voice: the server can transcribe speech; without it the browser runs its own model (frontend/src/lib/speech.ts)
    return {"ok": True, "gate": auth.enabled(), "demo": public_demo(), "voice": bool(env("GROQ_API_KEY"))}


@app.get("/api/health/details")
def health_details():
    """Public: build, uptime, configuration and latency percentiles. Nothing about the case."""
    return health_report.report()


@app.exception_handler(ConfigError)
def _config_error(_: Request, exc: ConfigError):
    return JSONResponse(status_code=400, content={"error": "config", "detail": str(exc)})


def _digest_or_404() -> dict:
    d = digest.load_digest()
    if not d:
        raise HTTPException(404, "No digest yet. Press Sync to read the matter from Clio.")
    return d


# ------------------------------------------------------------------- status / sync

@app.get("/api/status")
def status():
    d = db.get_setting("current_digest")
    row = db.one("SELECT created_at, record_count FROM digests WHERE content_hash=?", (d,)) if d else None
    return {"pipeline": digest.status(), "last_sync": db.get_setting("last_sync"), "clio": {**clio_auth.status(), "source": clio_source()},
            "llm_providers": available_providers(), "digest": {"content_hash": d, **(row or {})}, "firm_name": firm_name(),
            "public_demo": public_demo()}


@app.post("/api/sync")
def sync(force: bool = False):
    if force and public_demo():
        raise HTTPException(403, DEMO_LOCKED)
    digest.run_in_background(force)
    return {"started": True}


# ----------------------------------------------------------------------- attorney

@app.get("/api/digest")
def get_digest(user: str = "attorney"):
    """Cached digest + 'what changed since you last opened'. Never runs an LLM."""
    d = _digest_or_404()
    view = db.one("SELECT * FROM views WHERE user_id=?", (user,))
    compare_hash, since = None, None
    if view:
        if view["last_viewed_digest_hash"] != d["content_hash"]:
            compare_hash, since = view["last_viewed_digest_hash"], view["last_viewed_at"]
        else:  # this digest was already seen (e.g. a refresh): compare with the visit before
            compare_hash, since = view["previous_digest_hash"], view["previous_viewed_at"]
    prev = digest.load_digest(compare_hash) if compare_hash and compare_hash != d["content_hash"] else None
    changes = code_agents.detect_changes(prev, d) if prev else {"first_view": not view, "items": []}
    changes["since"] = since
    changes["last_viewed_at"] = since
    d["changes"] = changes
    return d


@app.post("/api/views/seen")
def mark_seen(user: str = "attorney"):
    d = _digest_or_404()
    view = db.one("SELECT * FROM views WHERE user_id=?", (user,))
    now = db.now_iso()
    with db.tx() as c:
        if view:
            # the visit being replaced becomes "previous", so a refresh still diffs against the real last visit
            c.execute("UPDATE views SET previous_digest_hash=last_viewed_digest_hash, previous_viewed_at=last_viewed_at, "
                      "last_viewed_digest_hash=?, last_viewed_at=? WHERE user_id=?", (d["content_hash"], now, user))
        else:
            c.execute("INSERT INTO views(user_id,last_viewed_digest_hash,last_viewed_at) VALUES(?,?,?)", (user, d["content_hash"], now))
    return {"ok": True, "at": now}


@app.get("/api/source/{source_type}/{source_id}")
def get_source(source_type: str, source_id: str):
    if source_type == "document":
        doc = db.one("SELECT id,name,folder,doc_type,page_count,scanned_pages,received_at FROM documents WHERE id=?", (source_id,))
        if not doc:
            raise HTTPException(404, "Document not found")
        return {"source_type": "document", **doc}
    row = db.one("SELECT * FROM sources WHERE source_type=? AND source_id=?", (source_type, source_id))
    if not row:
        raise HTTPException(404, "Source not found")
    row["meta"] = json.loads(row.pop("meta_json") or "{}")
    return row


@app.get("/api/documents/{doc_id}/file")
def document_file(doc_id: str):
    doc = db.one("SELECT name, local_path, clio_id FROM documents WHERE id=?", (doc_id,))
    if not doc:
        raise HTTPException(404, "Document not found")
    if not Path(doc["local_path"]).exists() and clio_source() == "fixture":
        # a database restored on another machine: render the fictional case's PDFs here
        from .source import fixture_documents
        local = next((d["local_path"] for d in fixture_documents() if d["id"] == doc_id), None)
        if local:
            with db.tx() as c:
                c.execute("UPDATE documents SET local_path=? WHERE id=?", (local, doc_id))
            doc["local_path"] = local
    if not Path(doc["local_path"]).exists() and clio_source() == "live" and str(doc["clio_id"]).isdigit():
        # hosted after a restart (or a database built on another machine): read the PDF from Clio again (GET only)
        from .clio_client import ClioReadClient
        from .config import DOC_CACHE_DIR
        local = DOC_CACHE_DIR / f"{doc['clio_id']}_{''.join(ch if ch.isalnum() or ch in '._-' else '_' for ch in doc['name'])}"
        if not local.exists():
            client = ClioReadClient(clio_auth.access_token(), on_unauthorized=clio_auth.refresh)
            try:
                local.write_bytes(client.download(doc["clio_id"]))
            finally:
                client.close()
        with db.tx() as c:
            c.execute("UPDATE documents SET local_path=? WHERE id=?", (str(local), doc_id))
        doc = {**doc, "local_path": str(local)}
    if not Path(doc["local_path"]).exists():
        raise HTTPException(404, "Document not found")
    return FileResponse(doc["local_path"], media_type="application/pdf", filename=doc["name"],
                        headers={"Content-Disposition": f'inline; filename="{doc["name"]}"'})


@app.get("/api/documents/{doc_id}/locate")
def locate(doc_id: str, quote: str, page: Optional[int] = None):
    """Page + highlight boxes for a quote. Falls back to the page without a box; never fails silently."""
    rows = db.query("SELECT page, text, words_json, method, width, height FROM doc_pages WHERE doc_id=? ORDER BY page", (doc_id,))
    if not rows:
        raise HTTPException(404, "Document has no pages")
    pages = [{"page": r["page"], "words": json.loads(r["words_json"])} for r in rows]
    found_page, res = find_page_for_quote(pages, quote, hint=page)
    target = found_page if res["bboxes"] else (page or found_page or 1)
    meta = rows[target - 1]
    return {"page": target, "bboxes": res["bboxes"] if found_page == target else [], "match": res["match"], "score": res["score"],
            "method": meta["method"], "width": meta["width"], "height": meta["height"],
            "note": None if res["bboxes"] else "Exact text not located on the page; opened the cited page without a highlight."}


@app.get("/api/documents/{doc_id}/pages/{page}")
def page_text(doc_id: str, page: int):
    row = db.one("SELECT text, method FROM doc_pages WHERE doc_id=? AND page=?", (doc_id, page))
    if not row:
        raise HTTPException(404)
    return row


@app.get("/api/events")
def events():
    return db.query("SELECT * FROM change_events ORDER BY created_at DESC LIMIT 100")


@app.get("/api/usage")
def usage():
    return usage_report()


# ---------------------------------------------------------------------- waterfall

class LienIn(BaseModel):
    name: str
    amount: float
    reduction: float = 0.0
    include: bool = True
    kind: str = "bill"


class WaterfallIn(BaseModel):
    gross: float
    fee_pct: float = DEFAULT_FEE_PCT
    liens: list[LienIn] = []
    expenses: list[float] | None = None
    save: bool = False


@app.get("/api/waterfall/settings")
def waterfall_settings():
    d = _digest_or_404()
    s = db.get_setting("waterfall", {}) or {}
    return {"fee_pct": s.get("fee_pct", DEFAULT_FEE_PCT), "gross": s.get("gross", d["waterfall"]["suggested_gross"]),
            "liens": [lien.__dict__ for lien in _ordered_liens(d, s)]}


@app.post("/api/waterfall")
def waterfall(inp: WaterfallIn):
    d = _digest_or_404()
    expenses = inp.expenses if inp.expenses is not None else [e["amount"] for e in d["waterfall"]["expenses"]]
    res = compute(WaterfallInput(gross=inp.gross, fee_pct=inp.fee_pct, expenses=expenses,
                                 liens=[Lien(**lien.model_dump()) for lien in inp.liens]))
    res["breakeven_gross"] = breakeven_gross(res["fee_pct"], res["costs"], res["lien_total"])
    if inp.save:
        db.set_setting("waterfall", {"fee_pct": inp.fee_pct, "gross": inp.gross, "order": [lien.name for lien in inp.liens],
                                     "liens": {lien.name: {"reduction": lien.reduction, "include": lien.include} for lien in inp.liens}})
        res["links_updated"] = len(sharing.refresh_links(d))  # a new scenario can move a provider's place in line
    return res


@app.post("/api/waterfall/reset")
def waterfall_reset():
    db.set_setting("waterfall", {})
    sharing.refresh_links(_digest_or_404())  # providers' place in line follows the reset too
    return waterfall_settings()


# ------------------------------------------------------------------------ sharing

@app.get("/api/providers")
def providers():
    return provider_contacts(db.get_setting("bundle", {}))


@app.get("/api/share/proposal/{provider_id}")
def share_proposal(provider_id: str):
    d = _digest_or_404()
    p = {x["id"]: x for x in provider_contacts(db.get_setting("bundle", {}))}.get(provider_id)
    if not p:
        raise HTTPException(404, "Unknown provider")
    out = propose(d, p)
    wf = provider_waterfall(d, p)
    if wf["liens"]:
        r = wf["liens"][0]
        out["candidates"].append({"id": "waterfall_position", "category": "bills", "suggested": "share",
                                  "reason": "This office's own balance and place in line; no other amounts.",
                                  "text": f"Your office's balance of ${r['billed']:,.2f} is number {r['position']} of {wf['count']} in the payment line "
                                          "under the firm's current working scenario.", "source": None})
    return out


class LinkIn(BaseModel):
    provider_id: str
    approved_ids: list[str]
    days: int = 30
    allow_privileged: bool = False  # the attorney confirmed sharing strategy or other providers' items


@app.post("/api/share/links")
def create_link(inp: LinkIn):
    d = _digest_or_404()
    p = {x["id"]: x for x in provider_contacts(db.get_setting("bundle", {}))}.get(inp.provider_id)
    if not p:
        raise HTTPException(404, "Unknown provider")
    try:
        return sharing.create_link(d, inp.provider_id, inp.approved_ids, inp.days, provider_waterfall(d, p), inp.allow_privileged)
    except sharing.PrivilegedShare as e:
        raise HTTPException(409, str(e)) from e


@app.get("/api/share/links")
def links():
    return sharing.list_links()


@app.post("/api/share/refresh")
def refresh_links():
    """Push the current digest to every live provider link now (also runs after every sync)."""
    return {"updated": sharing.refresh_links(_digest_or_404())}


@app.post("/api/share/links/{token}/revoke")
def revoke(token: str):
    sharing.revoke(token)
    return {"ok": True}


@app.get("/api/provider/{token}")
def provider_portal(token: str, request: Request, poll: bool = False):
    out = sharing.provider_view(token, request.client.host if request.client else "", request.headers.get("user-agent", ""), poll=poll)
    if out.get("error") == "not_found":
        raise HTTPException(404, "Link not found")
    return out


class SubIn(BaseModel):
    email: str


@app.post("/api/provider/{token}/subscribe")
def subscribe(token: str, inp: SubIn):
    if public_demo():  # a visitor's address would be stored on a server every visitor shares
        raise HTTPException(403, "Email updates are off on the public demo, so no visitor's address is stored.")
    return sharing.subscribe(token, inp.email)


# --------------------------------------------------------------------------- chat

class ChatIn(BaseModel):
    question: str
    history: list[dict] = []


@app.post("/api/chat")
def chat_attorney(inp: ChatIn):
    """Attorney assistant: answers only from verified case facts, with citations (behind the password gate)."""
    from . import chat
    return chat.attorney_chat(inp.question, inp.history)


@app.post("/api/provider/{token}/chat")
def chat_provider(token: str, inp: ChatIn):
    """Provider assistant: answers only from this link's approved, signed claims."""
    from . import chat
    out = chat.provider_chat(token, inp.question, inp.history)
    if out.get("error") == "not_found":
        raise HTTPException(404, "Link not found")
    return out


async def _transcribe(request: Request) -> dict:
    from . import chat
    audio = await request.body()
    try:
        return chat.transcribe(audio, request.headers.get("content-type", "audio/webm"))
    except OverflowError as e:
        raise HTTPException(413, "Recording too long (about 3 minutes max)") from e
    except LookupError as e:
        raise HTTPException(503, str(e)) from e
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/chat/transcribe")
async def transcribe_attorney(request: Request):
    return await _transcribe(request)


@app.post("/api/provider/{token}/transcribe")
async def transcribe_provider(token: str, request: Request):
    from .sharing import _now
    link = db.one("SELECT revoked, expires_at FROM share_links WHERE token=?", (token,))
    if not link or link["revoked"] or link["expires_at"] < _now().isoformat():
        raise HTTPException(404, "Link not found or no longer active")  # voice only for live links
    return await _transcribe(request)


@app.get("/.well-known/firm-key")
def firm_key():
    return {"alg": "Ed25519", "public_key": public_key_b64(), "firm": firm_name()}


# -------------------------------------------------------------------------- auth

@app.get("/auth/clio/login")
def clio_login():
    return RedirectResponse(clio_auth.authorize_url())


@app.get("/auth/clio/callback")
def clio_callback(code: str, state: str):
    clio_auth.exchange_code(code, state)
    return HTMLResponse("<p>Connected to Clio (read-only use). You can close this tab and press Sync in ClearCase.</p>")


# ----------------------------------------------------------------- built frontend
_dist = ROOT / "frontend" / "dist"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path == "mcp":  # the MCP endpoint takes POST only: no standing stream (see mcp_server.http_routes)
            raise HTTPException(405, "Method Not Allowed", headers={"Allow": "POST, DELETE"})
        if path.startswith(("api/", "auth/", ".well-known/", "mcp/")):  # unknown API paths are 404s, never the app shell
            raise HTTPException(404, "Not found")
        return FileResponse(_dist / "index.html")
