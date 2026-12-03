"""Per-client rate limits for the endpoints that spend LLM calls, CPU time or password attempts.

Sliding windows kept in memory (one process). The client is the connecting address; behind a proxy that appends
the real address to X-Forwarded-For, set TRUST_PROXY=1 to use the last entry. On Render (which sets RENDER=true and
whose proxy appends it) that is the default, or every visitor would share the proxy's limits; TRUST_PROXY=0 turns it
off. RATE_LIMITS=0 turns limits off.
"""
from __future__ import annotations

import math
import threading
import time
from collections import Counter, deque

from fastapi import Request
from fastapi.responses import JSONResponse

from .config import env


def _is_chat(path: str, method: str) -> bool:
    return method == "POST" and (path == "/api/chat" or (path.startswith("/api/provider/") and path.endswith("/chat")))


RULES = [  # (name, matches(path, method), [(max requests, window seconds), ...])
    ("chat", _is_chat, [(10, 60), (200, 86_400)]),
    ("voice", lambda p, m: m == "POST" and p.endswith("/transcribe"), [(5, 60), (60, 86_400)]),
    ("sync", lambda p, m: m == "POST" and p == "/api/sync", [(3, 600)]),
    ("login", lambda p, m: m == "POST" and p in ("/api/login", "/api/signup", "/api/demo/login"), [(10, 300)]),
    ("mcp", lambda p, m: m == "POST" and p == "/mcp", [(60, 60), (2000, 86_400)]),
]

_lock = threading.Lock()
_hits: dict[tuple[str, str], deque[float]] = {}
blocked: Counter[str] = Counter()  # 429s per rule since start, shown on /status


def enabled() -> bool:
    return env("RATE_LIMITS", "1") != "0"


def trust_proxy() -> bool:
    return env("TRUST_PROXY") == "1" or (env("TRUST_PROXY") == "" and env("RENDER") == "true")


def client_of(request: Request) -> str:
    if trust_proxy():
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd.strip():
            return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def check(rule: str, limits: list[tuple[int, int]], client: str, now: float | None = None) -> float:
    """Record one request. Returns 0 if allowed, else seconds until the client may try again."""
    now = time.time() if now is None else now
    longest = max(w for _, w in limits)
    with _lock:
        q = _hits.setdefault((rule, client), deque())
        while q and now - q[0] > longest:
            q.popleft()
        for limit, window in limits:
            recent = [t for t in q if now - t <= window]
            if len(recent) >= limit:
                return max(1.0, window - (now - recent[0]))
        q.append(now)
        if len(_hits) > 50_000:  # drop idle clients
            for key in [k for k, v in _hits.items() if not v or now - v[-1] > 86_400]:
                del _hits[key]
    return 0.0


def reset() -> None:
    with _lock:
        _hits.clear()
    blocked.clear()


async def middleware(request: Request, call_next):
    if enabled():
        path, method = request.url.path, request.method
        for name, matches, limits in RULES:
            if matches(path, method):
                wait = check(name, limits, client_of(request))
                if wait:
                    blocked[name] += 1
                    return JSONResponse(status_code=429, headers={"Retry-After": str(math.ceil(wait))},
                                        content={"error": "rate_limited",
                                                 "detail": f"Too many {name} requests. Try again in {math.ceil(wait)} s."})
                break
    return await call_next(request)
