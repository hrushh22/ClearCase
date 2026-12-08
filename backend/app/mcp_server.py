"""ClearCase over the Model Context Protocol: read-only, cited access to the case for any MCP client.

Every tool reads the cached digest, the verified facts or the case's own records. None syncs, writes, shares, signs
or saves a scenario. Every fact comes back with its source (record type and id, page, exact quote), so the client
can cite it and the attorney can open it in ClearCase.

stdio (desktop assistants, Cursor, MCP Inspector...):  python -m app.mcp_server   (from backend/)
HTTP:  POST /mcp on the running app, with the same sign-in as the API (Authorization: Bearer <session token>).
       MCP_PUBLIC=1 opens it without sign-in, and only works while the app serves the fictional demo case.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.responses import PlainTextResponse
from starlette.routing import Match, Route

from . import db
from .config import clio_source, env, public_demo
from .version import VERSION

INSTRUCTIONS = """Read-only access to one personal-injury case file in ClearCase (synced from Clio, or a fictional demo
case). Start with case_overview. Use search_case to find facts and ask_case for a direct, cited answer. Every result
carries its source (source_type, source_id, page, quote): cite it when you answer. A fact whose verified value is
not "supported" was not confirmed by the verifier; say so. The tools cannot change anything."""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
server = MCPServer("clearcase", title="ClearCase", version=VERSION, instructions=INSTRUCTIONS)


class Citation(BaseModel):
    source_type: str = Field(description="note, communication, task, calendar, document, custom_field, expense, matter or contact")
    source_id: str
    page: int | None = Field(None, description="page number, for documents")
    quote: str | None = Field(None, description="the exact words in the source that support the item")
    date: str | None = None


class Item(BaseModel):
    text: str
    kind: Literal["fact", "issue"] = Field(description="a verified fact, or a Case X-Ray issue (contradiction or gap)")
    type: str
    date: str | None = None
    amount: float | None = None
    verified: str | None = Field(None, description="supported, partial or quote_ok (quote found, meaning not yet checked)")
    source: Citation


class Figure(BaseModel):
    label: str
    value: float | None
    headline: str | None = None
    basis: str | None = None
    sources: list[Citation]


class Balance(BaseModel):
    name: str
    amount: float
    kind: str = Field(description="lien or bill")
    sources: list[Citation]


class Overview(BaseModel):
    matter: str | None
    title: str | None
    status: str | None
    data: str = Field(description="where the case comes from")
    digest_built_at: str
    stage: str
    stage_evidence: list[Citation]
    incident_date: str | None
    incident_source: Citation | None
    statute_of_limitations: str | None
    figures: list[Figure]
    medical_balances: list[Balance]
    open_issues: int
    overdue_tasks: int


class SearchResult(BaseModel):
    method: str = Field(description="retrieval method: hybrid (words + embeddings), dense, bm25 or lexical")
    results: list[Item]


class Answer(BaseModel):
    answer: str = Field(description="the answer, with [n] markers that refer to citations")
    citations: list[Citation]
    extractive: bool = Field(False, description="true when no language model was used: the answer lists matching verified items")


class Issue(BaseModel):
    id: str
    issue_type: str
    severity: str
    title: str
    explanation: str
    evidence: list[Citation]


class Issues(BaseModel):
    total: int
    issues: list[Issue]


class Event(BaseModel):
    date: str
    text: str
    category: str | None = None
    source: Citation


class Timeline(BaseModel):
    total: int
    events: list[Event]


class SourceText(BaseModel):
    source_type: str
    source_id: str
    title: str | None
    date: str | None
    page: int | None = None
    page_count: int | None = None
    text: str
    truncated: bool


class LienRow(BaseModel):
    name: str
    position: int
    billed: float
    net: float
    paid: float
    status: str


class Waterfall(BaseModel):
    gross: float
    fee_pct: float
    fee: float
    costs: float
    liens: list[LienRow]
    lien_total: float
    client_net: float
    breakeven_gross: float | None
    assumptions: list[str]


def _cite(d: dict) -> Citation:
    return Citation(source_type=d["source_type"], source_id=str(d["source_id"]), page=d.get("page"), quote=d.get("quote"),
                    date=d.get("date"))


def _digest() -> dict:
    from .digest import load_digest

    d = load_digest()
    if not d:
        raise ToolError("ClearCase has no digest yet. Press Sync in the app (or run scripts/sync.py) first.")
    return d


@server.tool(annotations=READ_ONLY)
def case_overview() -> Overview:
    """The case at a glance: matter, stage with evidence, incident date, statute of limitations, case value, insurance
    coverage, medical specials, firm spend, each provider's balance, and counts of open issues and overdue tasks."""
    from .xray import service as xray

    d = _digest()
    snap, k = d["snapshot"], d["kpis"]
    figures = [Figure(label="Case value", value=k["case_value"].get("value"), basis=k["case_value"].get("basis"),
                      sources=[_cite(s) for s in k["case_value"].get("sources", [])]),
               Figure(label="Insurance coverage", value=k["coverage"].get("value"), headline=k["coverage"].get("headline"),
                      basis=k["coverage"].get("basis"), sources=[_cite(s) for s in k["coverage"].get("sources", [])]),
               Figure(label="Medical specials", value=k["specials"].get("value"), headline=k["specials"].get("note"),
                      basis=k["specials"].get("basis"), sources=[_cite(s) for s in k["specials"].get("sources", [])]),
               Figure(label="Firm spend", value=k["firm_spend"].get("value"), basis=k["firm_spend"].get("basis"),
                      sources=[_cite(s) for s in k["firm_spend"].get("sources", [])])]
    inc = snap.get("incident")
    x = xray.latest() or {}
    return Overview(
        matter=snap.get("display_number"), title=snap.get("title"), status=snap.get("status"),
        data={"fixture": "fictional demo case", "mirror": "offline mirror of Clio data"}.get(d["source"].get("kind"), "Clio (read-only)"),
        digest_built_at=d["created_at"], stage=d["stage"]["stage"], stage_evidence=[_cite(e) for e in d["stage"].get("evidence", [])],
        incident_date=inc["date"] if inc else None, incident_source=_cite(inc["source"]) if inc else None,
        statute_of_limitations=snap.get("statute_of_limitations"), figures=figures,
        medical_balances=[Balance(name=p["name"], amount=p["amount"], kind=p["kind"], sources=[_cite(s) for s in p["sources"]])
                          for p in k["specials"].get("providers", [])],
        open_issues=x.get("total", 0), overdue_tasks=len(d["attention"].get("overdue", [])))


@server.tool(annotations=READ_ONLY)
def search_case(query: str, limit: int = 8) -> SearchResult:
    """Find verified facts and X-Ray issues that match a question or keywords, best first, each with its source.
    limit: 1 to 25."""
    from . import chat

    _digest()
    method = chat.retrieval_method()
    found = chat.rank(chat._items(), query, max(1, min(int(limit), 25)), method)
    return SearchResult(method=method, results=[
        Item(text=it["text"], kind=it["kind"], type=it["type"], date=it.get("date"), amount=it.get("amount"),
             verified=it.get("verify_status"), source=_cite(it)) for it in found])


@server.tool(annotations=READ_ONLY)
def ask_case(question: str) -> Answer:
    """Answer a question about the case from its verified facts only, with numbered citations. Without a language
    model connected, returns the best-matching verified facts instead of a written answer."""
    from . import chat

    _digest()
    r = chat.attorney_chat(question, [])
    return Answer(answer=r["answer"], citations=[_cite(c) for c in r.get("citations", [])], extractive=bool(r.get("extractive")))


@server.tool(annotations=READ_ONLY)
def list_issues(issue_type: Literal["contradiction", "amount_mismatch", "missing_evidence", "timeline_gap", "dependency"] | None = None,
                limit: int = 30) -> Issues:
    """Case X-Ray issues, most severe first: sources that contradict each other, amounts that disagree, missing
    evidence, timeline gaps and dependencies, each with the evidence for it."""
    from .xray import service as xray

    _digest()
    issues = [i for i in (xray.latest() or {}).get("issues", []) if not issue_type or i["issue_type"] == issue_type]
    return Issues(total=len(issues), issues=[
        Issue(id=i["id"], issue_type=i["issue_type"], severity=i["severity"], title=i["title"], explanation=i["explanation"],
              evidence=[_cite(e) for e in i.get("evidence_for") or []]) for i in issues[:max(1, min(int(limit), 100))]])


@server.tool(annotations=READ_ONLY)
def case_timeline(start: str | None = None, end: str | None = None, limit: int = 60) -> Timeline:
    """Dated events in order (incident, treatment, bills, correspondence, offers), each with its source.
    start and end are optional ISO dates (YYYY-MM-DD)."""
    events = [e for e in _digest()["timeline"]["events"] if e.get("date")
              and (not start or e["date"] >= start) and (not end or e["date"] <= end)]
    return Timeline(total=len(events), events=[Event(date=e["date"], text=e["text"], category=e.get("category"), source=_cite(e))
                                               for e in events[:max(1, min(int(limit), 300))]])


@server.tool(annotations=READ_ONLY)
def read_source(source_type: str, source_id: str, page: int | None = None) -> SourceText:
    """The text of a cited record (note, email, task...) or one page of a document, to check a quote in context."""
    _digest()
    limit = 8000
    if source_type == "document":
        doc = db.one("SELECT id, name, received_at, page_count FROM documents WHERE id=?", (source_id,))
        if not doc:
            raise ToolError(f"No document {source_id}")
        p = page or 1
        row = db.one("SELECT text FROM doc_pages WHERE doc_id=? AND page=?", (source_id, p))
        if not row:
            raise ToolError(f"Document {source_id} has no page {p} (it has {doc['page_count']})")
        text = row["text"]
        return SourceText(source_type="document", source_id=source_id, title=doc["name"], date=doc["received_at"], page=p,
                          page_count=doc["page_count"], text=text[:limit], truncated=len(text) > limit)
    row = db.one("SELECT title, date, text FROM sources WHERE source_type=? AND source_id=?", (source_type, source_id))
    if not row:
        raise ToolError(f"No {source_type} {source_id}")
    return SourceText(source_type=source_type, source_id=source_id, title=row["title"], date=row["date"],
                      text=row["text"][:limit], truncated=len(row["text"]) > limit)


class Extraction(BaseModel):
    model: str
    source_type: str
    source_id: str
    page: int | None = None
    facts: list[dict]


def extract_facts(source_type: str, source_id: str, page: int | None = None) -> Extraction:
    """Facts stated by one record or document page, each with its quote, read by the CaseTune model."""
    from .agents import casetune

    source = read_source(source_type, source_id, page)
    try:
        facts = casetune.extract(source.source_type, source.source_id, source.page, source.text)
    except Exception as e:  # the model server is optional and local; report, do not crash
        raise ToolError(f"CaseTune server unavailable ({type(e).__name__})") from e
    return Extraction(model=env("CASETUNE_MODEL") or "casetune", source_type=source.source_type,
                      source_id=source.source_id, page=source.page, facts=facts)


if env("CASETUNE_URL"):  # listed only when there is a model to call
    server.tool(annotations=READ_ONLY)(extract_facts)


@server.tool(annotations=READ_ONLY)
def settlement_waterfall(gross: float, fee_pct: float | None = None) -> Waterfall:
    """What the client would net from a gross settlement: attorney fee, case costs, then each medical lien or bill in
    the firm's saved payment order. Plain arithmetic; nothing is saved. fee_pct is a fraction (0.333 = 33.3%)."""
    from .scenario import ordered_liens
    from .waterfall import DEFAULT_FEE_PCT, WaterfallInput, breakeven_gross, compute

    d = _digest()
    saved = db.get_setting("waterfall", {}) or {}
    fee = saved.get("fee_pct", DEFAULT_FEE_PCT) if fee_pct is None else fee_pct
    try:
        res = compute(WaterfallInput(gross=gross, fee_pct=fee, expenses=[e["amount"] for e in d["waterfall"]["expenses"]],
                                     liens=ordered_liens(d, saved)))
    except ValueError as e:
        raise ToolError(str(e)) from e
    return Waterfall(gross=res["gross"], fee_pct=res["fee_pct"], fee=res["fee"], costs=res["costs"],
                     liens=[LienRow(**{k: r[k] for k in ("name", "position", "billed", "net", "paid", "status")}) for r in res["liens"]],
                     lien_total=res["lien_total"], client_net=res["client_net"],
                     breakeven_gross=breakeven_gross(res["fee_pct"], res["costs"], res["lien_total"]),
                     assumptions=d["waterfall"].get("assumptions", []))


def public() -> bool:
    """MCP_PUBLIC=1 (or the public demo, PUBLIC_DEMO=1) serves /mcp without sign-in, but only while the data is the
    fictional demo case."""
    return clio_source() == "fixture" and (env("MCP_PUBLIC") == "1" or public_demo())


def transport_security() -> TransportSecuritySettings:
    """Requests must name this server in Host (stops DNS rebinding against a local server with no sign-in)."""
    hosts = ["127.0.0.1", "localhost", "[::1]", "127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    for h in filter(None, [env("RENDER_EXTERNAL_HOSTNAME"), *env("MCP_ALLOWED_HOSTS").split(",")]):
        h = h.strip()
        hosts.append(h)
        origins.append(f"https://{h}")
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


_serving = False


@asynccontextmanager
async def http_lifespan():
    """Serves /mcp for one lifespan of the app. Stateless JSON: each request stands alone, so a restart drops nothing.
    The SDK's session manager runs only once, so each lifespan builds its own (tests start the app many times)."""
    global _serving
    server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True,
                               transport_security=transport_security())
    async with server.session_manager.run():
        _serving = True
        try:
            yield
        finally:
            _serving = False


class _Endpoint:
    async def __call__(self, scope, receive, send):
        if not _serving:
            await PlainTextResponse("MCP is starting", status_code=503)(scope, receive, send)
            return
        await server.session_manager.handle_request(scope, receive, send)


class _Route(Route):
    """Records itself in the scope as FastAPI's routes do, so request spans are named `POST /mcp`."""

    def matches(self, scope):
        match, child = super().matches(scope)
        if match is Match.FULL:
            child["route"] = self
        return match, child


def http_routes() -> list[Route]:
    """POST /mcp for the main app. GET (a standing stream for server-initiated messages) is answered 405, as the spec
    allows: this server never starts a message, and idle streams would only hold connections open."""
    return [_Route("/mcp", endpoint=_Endpoint(), methods=["POST", "DELETE"])]


if __name__ == "__main__":
    import logging
    import sys

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)  # stdout carries the protocol
    server.run("stdio")
