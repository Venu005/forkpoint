"""Recorded runs as OpenTelemetry traces (GenAI semantic conventions).

Spans are built after the fact from the event log, so any recorded run can be exported
with its real timings, and the agent loop needs no tracing code:

* ``invoke_agent forkpoint``: the whole run (root span)
* ``chat {model}``: each model call (summary calls made by compaction are marked)
* ``execute_tool {name}``: each tool call, with the policy decision

Message and tool contents are **not** exported: traces often leave the machine. Ids,
models, token counts, finish reasons, tool names, policy outcomes and errors are.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, Status, StatusCode

from forkpoint import __version__
from forkpoint.errors import ForkpointError
from forkpoint.record.events import Event, EventType

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

DEFAULT_ENDPOINT = "http://localhost:4318"
_FAILED_STOPS = {"error", "crashed", "refusal"}


class ExportError(ForkpointError):
    """The trace could not be delivered."""


def _ns(ts: datetime) -> int:
    return int(ts.timestamp() * 1_000_000_000)


def _provider_of(model: str) -> str:
    provider, sep, _ = model.partition(":")
    return provider if sep else ("anthropic" if model.startswith("claude-") else "unknown")


def emit_spans(  # noqa: PLR0912, PLR0915 - one branch per event type
    events: Sequence[Event], tracer: trace.Tracer
) -> int:
    """Create the spans for one run on ``tracer``; returns how many were created.

    Raises:
        ValueError: The events don't start with ``run.start``.
    """
    if not events or events[0].type is not EventType.RUN_START:
        raise ValueError("not a Forkpoint run log: the first event must be run.start")
    start = events[0]
    run_id = start.run_id
    model = str(start.payload.get("config", {}).get("model", "unknown"))
    end = next((e for e in reversed(events) if e.type is EventType.RUN_END), None)
    last = end or events[-1]

    root = tracer.start_span(
        "invoke_agent forkpoint",
        kind=SpanKind.INTERNAL,
        start_time=_ns(start.ts),
        attributes={
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "forkpoint",
            "gen_ai.provider.name": _provider_of(model),
            "gen_ai.request.model": model,
            "gen_ai.conversation.id": run_id,
            "forkpoint.run_id": run_id,
            "forkpoint.sandbox": str(start.payload.get("sandbox") or "none"),
            "forkpoint.version": str(start.payload.get("forkpoint_version", "")),
        },
    )
    if start.payload.get("parent_run_id"):
        root.set_attribute("forkpoint.parent_run_id", str(start.payload["parent_run_id"]))
        root.set_attribute("forkpoint.fork_step", int(start.payload.get("fork_step") or 0))
    context = trace.set_span_in_context(root)
    count = 1
    requests: dict[int, Event] = {}
    calls: dict[int, Event] = {}
    decisions: dict[str, dict[str, Any]] = {}

    def chat_span(request: Event, attributes: Mapping[str, Any]) -> trace.Span:
        config = request.payload.get("config", {})
        bare = str(config.get("model", model))
        span = tracer.start_span(
            f"chat {bare}",
            context=context,
            kind=SpanKind.CLIENT,
            start_time=_ns(request.ts),
            attributes={
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": _provider_of(model),
                "gen_ai.request.model": bare,
                "gen_ai.request.max_tokens": int(config.get("max_tokens") or 0),
                "forkpoint.step": request.step,
                "forkpoint.request_hash": str(request.payload.get("request_hash", "")),
                "forkpoint.compaction": request.payload.get("purpose") == "compaction",
                **attributes,
            },
        )
        return span

    for event in events:
        payload = event.payload
        if event.type is EventType.LLM_REQUEST:
            requests[event.seq] = event
        elif event.type is EventType.LLM_RESPONSE and event.parent_seq in requests:
            response = payload["response"]
            usage = response.get("usage", {})
            span = chat_span(
                requests[event.parent_seq],
                {
                    "gen_ai.response.model": str(response.get("model", "")),
                    "gen_ai.response.finish_reasons": [str(response.get("finish_reason", ""))],
                    "gen_ai.usage.input_tokens": int(usage.get("input_tokens", 0))
                    + int(usage.get("cache_read_tokens", 0))
                    + int(usage.get("cache_write_tokens", 0)),
                    "gen_ai.usage.output_tokens": int(usage.get("output_tokens", 0)),
                    "gen_ai.usage.cache_read.input_tokens": int(usage.get("cache_read_tokens", 0)),
                },
            )
            span.end(end_time=_ns(event.ts))
            count += 1
        elif event.type is EventType.ERROR and event.parent_seq in requests:
            span = chat_span(
                requests[event.parent_seq],
                {"error.type": str(payload.get("status_code") or "provider_error")},
            )
            span.set_status(Status(StatusCode.ERROR, str(payload.get("message", ""))[:500]))
            span.end(end_time=_ns(event.ts))
            count += 1
        elif event.type is EventType.TOOL_CALL:
            calls[event.seq] = event
        elif event.type is EventType.POLICY_DECISION:
            decisions[str(payload.get("tool_call_id"))] = payload
        elif event.type is EventType.TOOL_RESULT and event.parent_seq in calls:
            call = calls[event.parent_seq].payload["call"]
            result = payload["result"]
            decision = decisions.get(str(call["id"]), {})
            span = tracer.start_span(
                f"execute_tool {call['name']}",
                context=context,
                kind=SpanKind.INTERNAL,
                start_time=_ns(calls[event.parent_seq].ts),
                attributes={
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": str(call["name"]),
                    "gen_ai.tool.call.id": str(call["id"]),
                    "gen_ai.tool.type": "function",
                    "forkpoint.step": event.step,
                    "forkpoint.policy.action": str(decision.get("action", "none")),
                    "forkpoint.policy.outcome": str(decision.get("outcome", "none")),
                },
            )
            if result.get("is_error"):
                span.set_status(Status(StatusCode.ERROR, "tool returned an error"))
            span.end(end_time=_ns(event.ts))
            count += 1
        elif event.type is EventType.CONTEXT_COMPACTION:
            root.add_event(
                "context.compaction",
                attributes={
                    "forkpoint.before_step": int(payload.get("before_step", 0)),
                    "forkpoint.before_tokens": int(payload.get("before_tokens", 0)),
                    "forkpoint.after_tokens": int(payload.get("after_tokens", 0)),
                },
                timestamp=_ns(event.ts),
            )

    stop = str((end.payload if end else {}).get("stop_reason", "interrupted"))
    root.set_attribute("forkpoint.stop_reason", stop)
    root.set_attribute("forkpoint.steps", int((end.payload if end else {}).get("steps") or 0))
    usage = (end.payload if end else {}).get("usage") or {}
    root.set_attribute("gen_ai.usage.input_tokens", int(usage.get("input_tokens", 0)))
    root.set_attribute("gen_ai.usage.output_tokens", int(usage.get("output_tokens", 0)))
    if end and end.payload.get("cost_usd") is not None:
        root.set_attribute("forkpoint.cost_usd", float(end.payload["cost_usd"]))
    if end is None or stop in _FAILED_STOPS:
        message = str((end.payload if end else {}).get("error") or stop)
        root.set_status(Status(StatusCode.ERROR, message[:500]))
    root.end(end_time=_ns(last.ts))
    return count


def export_run(
    events: Sequence[Event],
    *,
    endpoint: str | None = None,
    headers: Mapping[str, str] | None = None,
    exporter: SpanExporter | None = None,
    timeout: float = 10.0,
) -> int:
    """Send one run to an OTLP/HTTP endpoint (or ``exporter``); returns the span count.

    Raises:
        ExportError: The backend didn't accept the spans.
    """
    capture = InMemorySpanExporter()
    provider = TracerProvider(
        resource=Resource.create({"service.name": "forkpoint", "service.version": __version__})
    )
    provider.add_span_processor(SimpleSpanProcessor(capture))
    count = emit_spans(events, provider.get_tracer("forkpoint"))
    provider.shutdown()
    spans = capture.get_finished_spans()

    target = exporter
    if target is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # noqa: PLC0415
            OTLPSpanExporter,
        )

        base = (endpoint or DEFAULT_ENDPOINT).rstrip("/")
        url = base if base.endswith("/v1/traces") else f"{base}/v1/traces"
        target = OTLPSpanExporter(endpoint=url, headers=dict(headers or {}), timeout=timeout)
    try:
        result = target.export(spans)
    finally:
        target.shutdown()
    if result is not SpanExportResult.SUCCESS:
        raise ExportError(f"the trace backend did not accept the spans ({endpoint or 'exporter'})")
    return count
