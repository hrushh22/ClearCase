"""Tracing: span names and nesting, what spans may never contain, the latency window, the public status report
and OTLP export."""
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel

from app import telemetry
from app.main import app

_memory: InMemorySpanExporter | None = None


def _spans() -> InMemorySpanExporter:
    """Every span the app finishes from now on, kept in memory."""
    global _memory
    if _memory is None:
        telemetry.tracer()
        _memory = InMemorySpanExporter()
        telemetry._provider.add_span_processor(SimpleSpanProcessor(_memory))
    _memory.clear()
    return _memory


def _texts(span) -> list[str]:
    return [span.name] + [str(v) for v in (span.attributes or {}).values()]


@pytest.fixture(scope="module")
def demo_run(request):
    """Spans from the demo case's pipeline run (the shared demo_case fixture, run after recording starts)."""
    mem = _spans()
    _, res = request.getfixturevalue("demo_case")
    return res, list(mem.get_finished_spans())


def test_pipeline_stages_are_children_of_one_sync_span(demo_run):
    res, spans = demo_run
    assert res["status"] == "built"
    root = next(s for s in spans if s.name == "pipeline sync")
    assert root.attributes["pipeline.result"] == "built"
    children = {s.name: s for s in spans if s.parent is not None and s.parent.span_id == root.context.span_id}
    for stage in ("fetch", "ingest", "extract", "verify", "digest", "share-refresh", "xray", "index", "backup"):
        assert f"pipeline {stage}" in children, stage
        assert children[f"pipeline {stage}"].context.trace_id == root.context.trace_id
    ocr = [s for s in spans if s.name == "ocr page"]
    assert ocr and all(s.parent.span_id == children["pipeline ingest"].context.span_id for s in ocr)
    assert children["pipeline extract"].attributes["pipeline.extraction.records"] > 0


class _Answer(BaseModel):
    answer: str


def test_llm_attempts_record_provider_and_tokens_and_follow_thread_pools(monkeypatch):
    from app import llm

    mem = _spans()
    monkeypatch.setenv("LOCAL_LLM_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(llm, "_call", lambda provider, prompt, images, schema=None: ('{"answer": "ok"}', 11, 3, "qwen-test"))
    prompt = f"Secret client detail {uuid.uuid4()}"
    with telemetry.span("parent") as parent, ThreadPoolExecutor(2) as pool:
        out = list(pool.map(telemetry.carry(lambda _: llm.complete_json("chat", prompt, _Answer)), [0]))
    assert out[0].answer == "ok"
    call = next(s for s in mem.get_finished_spans() if s.name == "llm local")
    assert call.parent.span_id == parent.get_span_context().span_id  # the pool thread kept the trace
    assert call.attributes["gen_ai.usage.input_tokens"] == 11
    assert call.attributes["gen_ai.usage.output_tokens"] == 3
    assert call.attributes["gen_ai.response.model"] == "qwen-test"
    assert call.attributes["clearcase.task"] == "chat"
    llm.complete_json("chat", prompt, _Answer)  # same question again: served from the cache
    assert [s.name for s in mem.get_finished_spans()].count("llm cache") == 1
    assert not any(prompt in t for s in mem.get_finished_spans() for t in _texts(s))


def test_request_spans_are_named_by_route_and_never_carry_tokens(monkeypatch):
    mem = _spans()
    c = TestClient(app)
    c.get("/api/provider/secret-token-123")
    c.get("/api/health?t=session-xyz")
    monkeypatch.setenv("ACCOUNTS", "1")
    assert c.get("/api/digest").status_code == 401  # stopped before routing: named by status
    names = [s.name for s in mem.get_finished_spans()]
    assert {"GET /api/provider/{token}", "GET /api/health", "GET 401"} <= set(names)
    assert not any(secret in t for s in mem.get_finished_spans() for t in _texts(s)
                   for secret in ("secret-token-123", "session-xyz"))


def test_status_report_is_public_and_says_nothing_about_the_case(demo_run, monkeypatch):
    from app import digest

    monkeypatch.setenv("ACCOUNTS", "1")
    r = TestClient(app).get("/api/health/details")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["version"] and body["commit"]
    assert body["data"]["source"] == "fixture" and body["data"]["digest_age_s"] is not None
    assert "pipeline sync" in body["latency"]["pipeline"]
    assert {"chat", "voice", "sync", "login"} <= set(body["rate_limits"]["rules"])
    d = digest.load_digest()
    snap = d["snapshot"]
    private = [snap["client"]["name"], snap["title"], snap["display_number"]]
    private += [f["text"] for f in d["facts"]] + [doc["name"] for doc in d["documents"]]
    text = json.dumps(body)
    assert not [p for p in private if p and len(p) >= 6 and p in text]


def test_latency_window_percentiles_and_errors():
    assert telemetry._pct([float(i) for i in range(1, 101)], 50) == 50.0
    assert telemetry._pct([float(i) for i in range(1, 101)], 95) == 95.0
    assert telemetry._pct([7.0], 95) == 7.0
    window = telemetry.LatencyWindow()
    provider = TracerProvider()
    provider.add_span_processor(window)
    tracer = provider.get_tracer("test")
    for _ in range(telemetry.WINDOW + 100):
        with tracer.start_as_current_span("x"):
            pass
    with pytest.raises(ValueError), tracer.start_as_current_span("x"):
        raise ValueError("boom")
    x = window.snapshot()["x"]
    assert x["count"] == telemetry.WINDOW + 101 and x["window"] == telemetry.WINDOW and x["errors"] == 1
    assert x["p50_ms"] <= x["p95_ms"] <= x["max_ms"]


def test_exporter_choice(monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "console")
    assert isinstance(telemetry._exporter_processor(), SimpleSpanProcessor)
    for value in ("", "none", "something-else"):
        monkeypatch.setenv("OTEL_TRACES_EXPORTER", value)
        assert telemetry._exporter_processor() is None


def test_buildkit_trace_socket_is_left_alone(monkeypatch):
    # what Docker BuildKit sets in RUN steps; exporting there failed every 5 s for the whole image build
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "otlp")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "unix:///dev/otel-grpc.sock")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", "grpc")
    assert telemetry._exporter_processor() is None
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    assert telemetry._exporter_processor() is None  # gRPC anywhere: this exporter speaks HTTP only
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", "http/protobuf")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:4318/v1/traces")
    processor = telemetry._exporter_processor()
    assert processor is not None
    processor.shutdown()


def test_otlp_export_reaches_a_collector(monkeypatch):
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    received = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("OTEL_TRACES_EXPORTER", "otlp")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
        provider = TracerProvider()
        provider.add_span_processor(telemetry._exporter_processor())
        with provider.get_tracer("test").start_as_current_span("pipeline sync"):
            pass
        provider.shutdown()  # flushes the batch
    finally:
        server.shutdown()
    path, body = received[0]
    assert path == "/v1/traces"
    req = ExportTraceServiceRequest.FromString(body)
    assert [s.name for rs in req.resource_spans for ss in rs.scope_spans for s in ss.spans] == ["pipeline sync"]
