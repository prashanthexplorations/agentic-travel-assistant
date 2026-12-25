import json
import os
from pathlib import Path
from typing import Sequence

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

TRACE_FILE = Path("logs/otel_traces.jsonl")

_IGNORED_SPAN_SUBSTRINGS = (
    "/health",
    "/auth/me",
    "/auth/keepalive",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon",
    "fastapi.dependencies",
    "fastapi.endpoint",
    "fastapi.serialization",
)


def _should_ignore_span(name: str) -> bool:
    lowered = (name or "").lower()
    return any(tok in lowered for tok in _IGNORED_SPAN_SUBSTRINGS)


class JsonlFileSpanExporter(SpanExporter):
    """Exports OpenTelemetry spans to a local JSONL file for PoC reporting."""

    def __init__(self, filepath: Path = TRACE_FILE) -> None:
        self.filepath = filepath
        self.filepath.parent.mkdir(parents=True, exist_ok=True)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            kept = [s for s in spans if not _should_ignore_span(s.name)]
            if not kept:
                return SpanExportResult.SUCCESS

            with self.filepath.open("a", encoding="utf-8") as f:
                for span in kept:
                    record = {
                        "name": span.name,
                        "trace_id": format(span.context.trace_id, "032x"),
                        "span_id": format(span.context.span_id, "016x"),
                        "parent_id": (
                            format(span.parent.span_id, "016x") if span.parent else None
                        ),
                        "start_time_ns": span.start_time,
                        "end_time_ns": span.end_time,
                        "duration_ms": (
                            round((span.end_time - span.start_time) / 1_000_000, 2)
                            if span.end_time and span.start_time
                            else 0.0
                        ),
                        "status": span.status.status_code.name,
                        "attributes": dict(span.attributes or {}),
                        "events": [
                            {"name": e.name, "attributes": dict(e.attributes or {})}
                            for e in (span.events or [])
                        ],
                    }
                    f.write(json.dumps(record, default=str) + "\n")
            return SpanExportResult.SUCCESS
        except Exception:
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        pass


_INITIALIZED = False


def init_telemetry(service_name: str = "travel-leisure-concierge") -> trace.Tracer:
    global _INITIALIZED
    if not _INITIALIZED:
        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(BatchSpanProcessor(JsonlFileSpanExporter()))
        trace.set_tracer_provider(provider)
        _INITIALIZED = True
    return trace.get_tracer(service_name)


def get_tracer() -> trace.Tracer:
    return trace.get_tracer("travel-leisure-concierge")