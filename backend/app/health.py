"""What the public status page shows: is the service up, which build, how fast, what is configured.

Nothing about the case itself: no names, amounts, document titles or pipeline messages (those name documents).
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from typing import Any

from . import db, ratelimit, telemetry
from .config import clio_source, env, public_demo

STARTED = time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _age_s(iso: str | None) -> int | None:
    try:
        return int(time.time() - datetime.fromisoformat(iso).timestamp()) if iso else None
    except ValueError:
        return None


def _memory_mb() -> dict[str, float | None]:
    current = peak = None
    try:
        with open("/proc/self/status") as f:  # Linux (Docker, Render)
            current = next((round(int(line.split()[1]) / 1024, 1) for line in f if line.startswith("VmRSS:")), None)
    except OSError:
        pass
    try:
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # bytes on macOS, KiB on Linux
        peak = round(rss / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
    except ImportError:
        pass
    return {"rss_mb": current, "peak_rss_mb": peak}


def _group(spans: dict[str, dict]) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = {"http": {}, "pipeline": {}, "llm": {}, "mcp": {}, "other": {}}
    for name, stats in spans.items():
        head = name.split(" ", 1)[0]
        group = ("http" if head.isupper() else head if head in ("pipeline", "llm")
                 else "mcp" if "/" in head or head == "initialize" else "other")
        out[group][name] = stats
    return out


def _prebuilt() -> dict | None:
    """When the demo case came with the image: when it was built and how big it is."""
    from . import prebuilt

    m = prebuilt.manifest() if clio_source() == "fixture" else None
    return {k: m.get(k) for k in ("built_at", "seconds", "facts", "embeddings")} if m else None


def report() -> dict[str, Any]:
    from . import chat, digest, embed
    from .llm import available_providers, replay_only
    from .version import VERSION, commit

    h = db.get_setting("current_digest")
    row = db.one("SELECT created_at FROM digests WHERE content_hash=?", (h,)) if h else None
    pipe = digest.status()
    return {
        "ok": True,
        "version": VERSION, "commit": commit(), "started_at": _iso(STARTED), "uptime_s": int(time.time() - STARTED),
        "data": {"source": clio_source(), "public_demo": public_demo(), "prebuilt": _prebuilt(),
                 "digest_built_at": row["created_at"] if row else None,
                 "digest_age_s": _age_s(row["created_at"]) if row else None,
                 "pipeline": {"running": pipe["running"], "last_started_at": pipe["started_at"],
                              "last_finished_at": pipe["finished_at"], "last_run_failed": bool(pipe["error"])}},
        "llm": {"providers": available_providers(), "replay_only": replay_only()},
        "retrieval": {"method": chat.retrieval_method(), "embedding_model": embed.MODEL_ID if embed.available() else None},
        "rate_limits": {"enabled": ratelimit.enabled(),
                        "client": "last X-Forwarded-For entry" if ratelimit.trust_proxy() else "connection address",
                        "rules": {name: [{"max": n, "per_s": w} for n, w in limits] for name, _, limits in ratelimit.RULES},
                        "blocked": dict(ratelimit.blocked)},
        "latency": _group(telemetry.window.snapshot()),
        "memory": _memory_mb(),
        "tracing": {"exporter": (env("OTEL_TRACES_EXPORTER") or "none").lower(), "window_per_span": telemetry.WINDOW},
    }
