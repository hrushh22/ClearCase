"""Tracing with OpenTelemetry, and the latency numbers shown on the public status page.

Spans are named so their count stays small: one per API request named by its route template
(`GET /api/digest`; requests stopped before routing are named by status, `POST 429`), one per pipeline stage
(`pipeline extract`), one per LLM attempt (`llm groq`, with gen_ai.* token counts) or answer served from the
cache (`llm cache`), one per OCR'd page (`ocr page`), one per chat retrieval (`chat retrieve`), and the MCP SDK's
own span per tool call (`tools/call search_case`). URLs, queries,
prompts and case text are never recorded: provider links and session tokens travel in paths and query strings.

Every finished span feeds an in-memory window (the last 500 per name) for p50/p95 on /status. Export is
optional: OTEL_TRACES_EXPORTER=console prints spans to stdout; =otlp sends them to OTEL_EXPORTER_OTLP_ENDPOINT
(any OTLP/HTTP collector, e.g. Jaeger), using the opentelemetry-exporter-otlp-proto-http package. OTLP over gRPC is
not supported (spans then stay in memory).
"""
from __future__ import annotations

import logging
import math
import threading
from collections import Counter, deque
from contextlib import contextmanager
from typing import Any, Iterator

from fastapi import Request
from opentelemetry import context as otel_context, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.trace import Span, SpanKind, Status, StatusCode, Tracer

from .config import env

log = logging.getLogger("clearcase.telemetry")
WINDOW = 500


class LatencyWindow(SpanProcessor):
    """Keeps the durations of the last WINDOW spans of each name, plus all-time counts and errors."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ms: dict[str, deque[float]] = {}
        self.count: Counter[str] = Counter()
        self.errors: Counter[str] = Counter()

    def on_end(self, span: ReadableSpan) -> None:
        if span.start_time is None or span.end_time is None:
            return
        ms = (span.end_time - span.start_time) / 1e6
        with self._lock:
            self._ms.setdefault(span.name, deque(maxlen=WINDOW)).append(ms)
            self.count[span.name] += 1
            if span.status.status_code is StatusCode.ERROR:
                self.errors[span.name] += 1

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            items = {name: (sorted(q), q[-1]) for name, q in self._ms.items()}
            count, errors = dict(self.count), dict(self.errors)
        return {name: {"count": count[name], "errors": errors.get(name, 0), "window": len(ms), "last_ms": round(last, 1),
                       "p50_ms": _pct(ms, 50), "p95_ms": _pct(ms, 95), "max_ms": round(ms[-1], 1)}
                for name, (ms, last) in sorted(items.items())}

    def reset(self) -> None:
        with self._lock:
            self._ms.clear()
            self.count.clear()
            self.errors.clear()


def _pct(sorted_ms: list[float], p: int) -> float:
    """Nearest-rank percentile."""
    return round(sorted_ms[max(0, math.ceil(p / 100 * len(sorted_ms)) - 1)], 1)


window = LatencyWindow()
_provider: TracerProvider | None = None
_tracer: Tracer | None = None
_setup_lock = threading.Lock()


def _exporter_processor() -> SpanProcessor | None:
    kind = (env("OTEL_TRACES_EXPORTER") or "").lower()
    if kind == "console":
        return SimpleSpanProcessor(ConsoleSpanExporter())
    if kind == "otlp":
        # Docker BuildKit sets these in RUN steps (the image build runs the pipeline): OTLP over gRPC on a unix
        # socket, which this HTTP exporter cannot reach
        endpoint = env("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or env("OTEL_EXPORTER_OTLP_ENDPOINT")
        protocol = (env("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL") or env("OTEL_EXPORTER_OTLP_PROTOCOL") or "http/protobuf").lower()
        if endpoint.startswith("unix:") or protocol == "grpc":
            log.warning("OTLP over gRPC or a unix socket (%s) is not supported, only OTLP/HTTP; spans stay in memory",
                        endpoint or protocol)
            return None
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        except ImportError:
            log.warning("OTEL_TRACES_EXPORTER=otlp needs opentelemetry-exporter-otlp-proto-http; spans stay in memory")
            return None
        return BatchSpanProcessor(OTLPSpanExporter())  # reads OTEL_EXPORTER_OTLP_ENDPOINT / _HEADERS
    if kind and kind != "none":
        log.warning("Unknown OTEL_TRACES_EXPORTER=%s; spans stay in memory", kind)
    return None


def tracer() -> Tracer:
    global _provider, _tracer
    if _tracer is None:
        with _setup_lock:
            if _tracer is None:
                from .version import VERSION, commit
                _provider = TracerProvider(resource=Resource.create(
                    {"service.name": "clearcase", "service.version": VERSION, "service.instance.id": commit()}))
                _provider.add_span_processor(window)
                exp = _exporter_processor()
                if exp:
                    _provider.add_span_processor(exp)
                _tracer = _provider.get_tracer("clearcase")
                trace.set_tracer_provider(_provider)  # the MCP SDK's own spans (tools/call <name>) land here too
    return _tracer


def flush() -> None:
    """Send buffered spans to the exporter (called when the app stops). The provider shuts itself down at exit, so an
    app started again in the same process (as tests do) keeps tracing."""
    if _provider is not None:
        _provider.force_flush()


@contextmanager
def span(name: str, attributes: dict[str, Any] | None = None, kind: SpanKind = SpanKind.INTERNAL) -> Iterator[Span]:
    """A span that records an exception and marks itself as an error if the block raises."""
    with tracer().start_as_current_span(name, kind=kind, attributes=attributes) as s:
        yield s


def carry(fn):
    """Wrap a function given to a thread pool so its spans stay children of the caller's span."""
    ctx = otel_context.get_current()

    def run(*args, **kwargs):
        token = otel_context.attach(ctx)
        try:
            return fn(*args, **kwargs)
        finally:
            otel_context.detach(token)
    return run


async def middleware(request: Request, call_next):
    if not request.url.path.startswith(("/api/", "/mcp")):
        return await call_next(request)
    method = request.method
    with span(method, {"http.request.method": method}, kind=SpanKind.SERVER) as s:
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", None)
        s.update_name(f"{method} {route}" if route else f"{method} {response.status_code}")
        if route:
            s.set_attribute("http.route", route)
        s.set_attribute("http.response.status_code", response.status_code)
        if response.status_code >= 500:
            s.set_status(Status(StatusCode.ERROR))
        return response
