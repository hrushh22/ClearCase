"""The static demo for GitHub Pages: every answer the app needs for the fictional demo case, written as files.

    python -m app.static_demo --out ../frontend/dist/demo

The case is built exactly as in the Docker image (app/prebuilt.py: no model keys), then each read the app makes is
recorded through the real API, so the files are what the server would answer:
  * the digest, X-Ray, events, providers, share proposals and the waterfall settings
  * every source record and PDF, and the highlight boxes for every quote the app can cite
  * X-Ray time travel: one file per distinct day (most days repeat the day before), and a day -> file index
  * a demo provider link and its page
  * the stress test, and the answers to the suggested chat questions; plus the citable chat items, which the
    browser ranks itself for any other question (word overlap, as the server does without a model)
manifest.json maps each request ("GET /api/digest?user=attorney") to its file. The frontend reads from these while
the live server sleeps, and switches to the live server when asked (frontend/src/lib/demo.ts).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from .config import ROOT

SUGGESTIONS = ROOT / "frontend" / "src" / "lib" / "suggestions.json"
LINK_DAYS = 365
CHAT_FIELDS = ("kind", "fact_id", "type", "text", "date", "entity", "source_type", "source_id", "page", "quote", "verify_status")


def _walk(x: Any):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


def export(out: Path, days: int | None = None) -> dict:
    """Write the static demo to `out`. `days` limits time travel to the first n days (tests). Sets this process's
    environment: run it in a process of its own."""
    from . import prebuilt

    out = out.resolve()
    (out / "r").mkdir(parents=True, exist_ok=True)
    info = prebuilt.build(Path(tempfile.mkdtemp()) / "prebuilt")
    os.environ.update(ACCOUNTS="0", PUBLIC_DEMO="0", RATE_LIMITS="0")

    from fastapi.testclient import TestClient

    from . import chat, db
    from .main import app

    c = TestClient(app)  # no lifespan: nothing syncs while recording
    files: dict[str, str] = {}
    recorded: list[Any] = []

    def put(key: str, body: bytes, ext: str = "json") -> str:
        name = f"r/{hashlib.sha256(body).hexdigest()[:16]}.{ext}"
        if not (out / name).exists():
            (out / name).write_bytes(body)
        files[key] = name
        return name

    def call(method: str, path: str, body: dict | None = None) -> Any:
        r = c.request(method, path, json=body)
        if r.status_code != 200:
            raise SystemExit(f"{method} {path} -> {r.status_code} {r.text[:200]}")
        data = r.json()
        recorded.append(data)
        put(f"{method} {unquote(path)}", r.content)
        return data

    put("GET /api/health", json.dumps({"ok": True, "gate": False, "demo": False, "static": True}).encode())
    for path in ("/api/status", "/api/digest?user=attorney", "/api/events", "/api/waterfall/settings"):
        call("GET", path)
    current = call("GET", "/api/attorney/xray")
    call("POST", "/api/attorney/xray/stress-test?force=false")

    providers = call("GET", "/api/providers")
    proposals = {p["id"]: call("GET", f"/api/share/proposal/{quote(p['id'], safe='')}") for p in providers}
    first = providers[0]["id"]
    link = c.post("/api/share/links", json={"provider_id": first, "days": LINK_DAYS,
                                            "approved_ids": [x["id"] for x in proposals[first]["candidates"] if x["suggested"] == "share"]})
    token = link.json()["token"]
    call("GET", "/api/share/links")
    call("GET", f"/api/provider/{token}")

    for s in db.query("SELECT source_type, source_id FROM sources"):
        call("GET", f"/api/source/{s['source_type']}/{quote(s['source_id'], safe='')}")
    docs = [d["id"] for d in db.query("SELECT id FROM documents")]
    for d in docs:
        call("GET", f"/api/source/document/{quote(d, safe='')}")
        r = c.get(f"/api/documents/{quote(d, safe='')}/file")
        put(f"GET /api/documents/{d}/file", r.content, "pdf")

    # X-Ray time travel: the slider asks for any day from the incident to today
    start = dt.date.fromisoformat((current.get("incident_date") or "")[:10] or recorded[1]["snapshot"]["open_date"][:10])
    end = dt.date.today() if days is None else min(dt.date.today(), start + dt.timedelta(days=days))
    ranges, label, day = [], None, start
    while day <= end:
        x = c.get(f"/api/attorney/xray?as_of={day}").json()
        label = label or x["label"].replace(str(day), "{as_of}")
        for k in ("as_of", "label"):
            x.pop(k, None)
        name = put(f"XRAY {day}", json.dumps(x).encode())
        if not ranges or ranges[-1][1] != name:
            ranges.append([str(day), name])
        files.pop(f"XRAY {day}")
        day += dt.timedelta(days=1)

    # answers for the suggested questions, and the items the browser ranks for any other question
    asked = json.loads(SUGGESTIONS.read_text())["attorney"]
    answers = {q.strip().lower(): call("POST", "/api/chat", {"question": q, "history": []}) for q in asked}
    items = [{k: it.get(k) for k in CHAT_FIELDS} for it in chat._key_items() + chat._items()]

    # highlight boxes for every document quote anything above can cite
    cites: set[tuple[str, int | None, str]] = set()
    for o in [*_walk(recorded), *_walk(items)]:
        if o.get("source_type") == "document" and o.get("quote") and o.get("source_id") in docs:
            cites.add((o["source_id"], o.get("page") or None, o["quote"]))
    locate = {}
    for doc, page, q in sorted(cites, key=lambda t: (t[0], t[1] or 0, t[2])):
        path = f"/api/documents/{quote(doc, safe='')}/locate?quote={quote(q, safe='')}" + (f"&page={page}" if page else "")
        locate[f"{doc}|{page or ''}|{q}"] = c.get(path).json()

    manifest = {
        "version": 1, "built_at": info["built_at"], "commit": info["commit"], "case": info["case"], "facts": info["facts"],
        "files": files,
        "xray": {"label": label, "ranges": ranges},
        "chat": put("CHAT", json.dumps({"answers": answers, "items": items}).encode()),
        "locate": put("LOCATE", json.dumps(locate).encode()),
        "provider_token": token,
    }
    for k in ("CHAT", "LOCATE"):
        files.pop(k)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    return {"files": len(files), "xray_days": (end - start).days + 1, "xray_files": len({n for _, n in ranges}),
            "quotes": len(locate), "answers": len(answers), "items": len(items), "mb": round(size / 1e6, 2)}


if __name__ == "__main__":
    target = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else ROOT / "frontend" / "public" / "demo"
    print(json.dumps(export(target), indent=1))
