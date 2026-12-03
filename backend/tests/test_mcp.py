"""The MCP server: read-only tools whose every citation leads back to the words it quotes, the same waterfall as the
app, sign-in on HTTP, protection from DNS rebinding, and the stdio transport end to end."""
import asyncio
import os
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client, StdioServerParameters

from app import db, main, mcp_server

BACKEND = Path(__file__).resolve().parents[1]
TOOLS = {"case_overview", "search_case", "ask_case", "list_issues", "case_timeline", "read_source", "settlement_waterfall"}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
           "MCP-Protocol-Version": "2025-06-18"}


def _run(coro):
    return asyncio.run(coro)


async def _call(name: str, args: dict | None = None):
    async with Client(mcp_server.server) as c:
        return await c.call_tool(name, args or {})


def _ok(name: str, args: dict | None = None) -> dict:
    res = _run(_call(name, args))
    assert not res.is_error, res.content
    return res.structured_content


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def test_tools_are_listed_read_only_with_output_schemas(demo_case):
    async def go():
        async with Client(mcp_server.server) as c:
            return (await c.list_tools()).tools
    tools = _run(go())
    assert {t.name for t in tools} == TOOLS
    for t in tools:
        a = t.annotations
        assert a.read_only_hint and not a.destructive_hint and a.idempotent_hint and not a.open_world_hint, t.name
        assert t.output_schema and t.description, t.name


def test_every_citation_leads_to_a_source_that_holds_its_quote(demo_case):
    cites = []
    ov = _ok("case_overview")
    assert ov["data"] == "fictional demo case" and ov["matter"] and ov["figures"]
    cites += ov["stage_evidence"] + [ov["incident_source"]] + [s for f in ov["figures"] for s in f["sources"]]
    cites += [s for b in ov["medical_balances"] for s in b["sources"]]
    for q in ("medical bills", "lien", "insurance policy limits", "settlement offer", "date of the incident"):
        found = _ok("search_case", {"query": q, "limit": 10})["results"]
        assert found, q
        cites += [r["source"] for r in found]
    issues = _ok("list_issues", {"limit": 100})
    assert issues["total"] == len(issues["issues"]) > 0
    cites += [e for i in issues["issues"] for e in i["evidence"]]
    cites += [e["source"] for e in _ok("case_timeline", {"limit": 300})["events"]]
    cites += _ok("ask_case", {"question": "What are the medical bills?"})["citations"]

    unique = {(c["source_type"], c["source_id"], c.get("page"), c.get("quote")) for c in cites if c}
    assert len(unique) > 50
    assert {t for t, *_ in unique} >= {"note", "communication", "document"}
    missing = []
    for source_type, source_id, page, quote in sorted(unique, key=str):
        src = _ok("read_source", {"source_type": source_type, "source_id": source_id, "page": page})
        assert src["source_type"] == source_type and src["source_id"] == source_id
        if quote and _norm(quote) not in _norm(src["text"]):
            missing.append((source_type, source_id, page, quote))
    assert not missing, missing[:5]


def test_timeline_and_issue_filters(demo_case):
    events = _ok("case_timeline", {"start": "2025-04-01", "end": "2025-04-30", "limit": 300})["events"]
    assert events and all("2025-04-01" <= e["date"] <= "2025-04-30" for e in events)
    issues = _ok("list_issues", {"issue_type": "contradiction"})["issues"]
    assert issues and {i["issue_type"] for i in issues} == {"contradiction"}


def test_tool_errors_are_reported_not_raised(demo_case, monkeypatch):
    res = _run(_call("read_source", {"source_type": "note", "source_id": "no-such-note"}))
    assert res.is_error and "No note no-such-note" in res.content[0].text
    res = _run(_call("read_source", {"source_type": "document", "source_id": "doc-1", "page": 999}))
    assert res.is_error and "has no page 999" in res.content[0].text
    res = _run(_call("settlement_waterfall", {"gross": -5}))
    assert res.is_error
    from app import digest

    monkeypatch.setattr(digest, "load_digest", lambda: None)
    res = _run(_call("search_case", {"query": "lien"}))
    assert res.is_error and "no digest yet" in res.content[0].text


def test_waterfall_matches_the_app_and_saves_nothing(demo_case, monkeypatch):
    monkeypatch.setattr(main, "_startup", lambda: None)
    c = TestClient(main.app)
    liens = c.get("/api/waterfall/settings").json()["liens"]
    liens = liens[::-1]
    liens[0]["reduction"] = 0.25
    liens[-1]["include"] = False
    app_res = c.post("/api/waterfall", json={"gross": 85000, "fee_pct": 0.4, "liens": liens, "save": True}).json()
    saved = db.get_setting("waterfall", {})
    try:
        mcp_res = _ok("settlement_waterfall", {"gross": 85000})
        assert mcp_res["fee_pct"] == 0.4
        assert mcp_res["client_net"] == app_res["client_net"] and mcp_res["fee"] == app_res["fee"]
        assert [(r["name"], r["paid"]) for r in mcp_res["liens"]] == [(r["name"], r["paid"]) for r in app_res["liens"]]
        assert mcp_res["breakeven_gross"] == app_res["breakeven_gross"]
        assert _ok("settlement_waterfall", {"gross": 85000, "fee_pct": 0.25})["fee"] == round(85000 * 0.25, 2)
        assert db.get_setting("waterfall", {}) == saved  # nothing the MCP tools do is saved
    finally:
        c.post("/api/waterfall/reset")


def _rpc(c: TestClient, method: str, params: dict | None = None, headers: dict | None = None):
    return c.post("/mcp", headers={**HEADERS, **(headers or {})},
                  json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_http_needs_sign_in_unless_public_demo(demo_case, monkeypatch):
    monkeypatch.setattr(main, "_startup", lambda: None)
    monkeypatch.setenv("ACCOUNTS", "1")
    monkeypatch.delenv("MCP_PUBLIC", raising=False)
    call = {"name": "case_timeline", "arguments": {"limit": 1}}
    with TestClient(main.app) as c:
        assert _rpc(c, "tools/call", call).status_code == 401
        tok = c.post("/api/signup", json={"email": "mcp@firm.com", "password": "mcp-test-pass"}).json()["token"]
        auth = {"Authorization": f"Bearer {tok}"}
        init = _rpc(c, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "test", "version": "1"}}, auth)
        assert init.status_code == 200 and init.json()["result"]["serverInfo"]["name"] == "clearcase"
        r = _rpc(c, "tools/call", call, auth)
        assert r.status_code == 200 and not r.json()["result"].get("isError")
        assert r.json()["result"]["structuredContent"]["events"][0]["source"]["source_id"]

        monkeypatch.setenv("MCP_PUBLIC", "1")  # the public demo: no sign-in, fictional data only
        assert _rpc(c, "tools/call", call).status_code == 200
        monkeypatch.setenv("CLIO_SOURCE", "clio")  # never for a real Clio account
        assert not mcp_server.public()
        assert _rpc(c, "tools/call", call).status_code == 401


def test_http_refuses_foreign_hosts_and_origins_and_standing_streams(demo_case, monkeypatch):
    monkeypatch.setattr(main, "_startup", lambda: None)
    with TestClient(main.app) as c:
        assert _rpc(c, "tools/list").status_code == 200
        assert _rpc(c, "tools/list", headers={"Host": "attacker.example"}).status_code == 421
        assert _rpc(c, "tools/list", headers={"Origin": "https://attacker.example"}).status_code == 403
        r = c.get("/mcp")
        assert r.status_code == 405 and set(r.headers["allow"].replace(" ", "").split(",")) == {"POST", "DELETE"}


def test_mcp_calls_are_traced_and_shown_on_the_status_page(demo_case, monkeypatch):
    from app import telemetry

    monkeypatch.setattr(main, "_startup", lambda: None)
    with TestClient(main.app) as c:
        _rpc(c, "tools/call", {"name": "search_case", "arguments": {"query": "secret query words"}})
        status = c.get("/api/health/details").json()
    assert status["latency"]["mcp"]["tools/call search_case"]["count"] >= 1
    assert status["latency"]["http"]["POST /mcp"]["count"] >= 1
    assert "secret query words" not in str(telemetry.window.snapshot())


def test_stdio_server_end_to_end(demo_case):
    tmp, _ = demo_case
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp}/pipeline.db", "CLIO_SOURCE": "fixture", "FIXTURE_CASE": "demo"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], cwd=str(BACKEND), env=env)

    async def go():
        async with Client(params, read_timeout_seconds=60) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            ov = await c.call_tool("case_overview", {})
            found = await c.call_tool("search_case", {"query": "lien", "limit": 3})
            return names, ov, found
    names, ov, found = _run(go())
    assert names == TOOLS
    assert not ov.is_error and ov.structured_content["matter"] == _ok("case_overview")["matter"]
    assert not found.is_error and found.structured_content["results"]


@pytest.mark.parametrize("value", ["", "0", "yes"])
def test_public_mode_needs_exactly_one(value, monkeypatch):
    monkeypatch.setenv("CLIO_SOURCE", "fixture")
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    monkeypatch.setenv("MCP_PUBLIC", value)
    assert not mcp_server.public()
