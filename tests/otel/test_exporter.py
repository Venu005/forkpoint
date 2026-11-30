from pathlib import Path

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from forkpoint.errors import ProviderError
from forkpoint.loop import RunConfig
from forkpoint.models import ToolCall, Usage
from forkpoint.otel.exporter import ExportError, emit_spans, export_run
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.events import Event
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.tools import ToolRegistry
from forkpoint.tools.demo import DEMO_TOOLS

FIXTURES = Path(__file__).parents[1] / "fixtures" / "runs"
USAGE = Usage(input_tokens=1_000, output_tokens=100, cache_read_tokens=500)


def load(name: str) -> list[Event]:
    lines = (FIXTURES / f"{name}.jsonl").read_text().splitlines()
    return [Event.model_validate_json(line) for line in lines if line]


async def record(tmp_path: Path, script: list) -> list[Event]:  # type: ignore[type-arg]
    store = RunStore(tmp_path / "home")
    policy = Policy.from_yaml("default: allow\ntools:\n  current_time: deny\n")
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), policy)
    try:
        run_id, _ = await run_recorded(
            "compute",
            RunConfig(model="claude-opus-5-5"),
            FakeProvider(script),
            gate,
            store=store,
            redactor=Redactor(),
            gate=gate,
        )
    except RuntimeError:
        run_id = store.list_runs()[0].id
    return store.read_events(run_id)


async def test_spans_follow_genai_conventions(tmp_path: Path) -> None:
    events = await record(
        tmp_path,
        [
            tool_response(
                ToolCall(id="a", name="calculator", arguments={"expression": "2*3"}),
                ToolCall(id="b", name="current_time"),
                usage=USAGE,
            ),
            text_response("6", usage=USAGE),
        ],
    )
    capture = InMemorySpanExporter()
    assert export_run(events, exporter=capture) == 5
    spans = {s.name: s for s in capture.get_finished_spans()}
    assert set(spans) == {
        "invoke_agent forkpoint",
        "chat claude-opus-5-5",
        "execute_tool calculator",
        "execute_tool current_time",
    }

    root = spans["invoke_agent forkpoint"]
    assert root.parent is None
    assert root.attributes["gen_ai.operation.name"] == "invoke_agent"
    assert root.attributes["gen_ai.provider.name"] == "anthropic"
    assert root.attributes["forkpoint.stop_reason"] == "completed"
    assert root.attributes["gen_ai.conversation.id"] == events[0].run_id
    assert root.status.status_code is StatusCode.UNSET
    assert root.resource.attributes["service.name"] == "forkpoint"

    chats = [s for s in capture.get_finished_spans() if s.name.startswith("chat")]
    assert len(chats) == 2
    for chat in chats:
        assert chat.parent is not None
        assert chat.parent.span_id == root.context.span_id
        assert chat.attributes["gen_ai.usage.input_tokens"] == 1_500  # incl. cache reads
        assert chat.attributes["gen_ai.usage.output_tokens"] == 100
        assert chat.start_time <= chat.end_time
        assert root.start_time <= chat.start_time
    assert chats[0].attributes["gen_ai.response.finish_reasons"] == ("tool_use",)

    tool = spans["execute_tool calculator"]
    assert tool.attributes["gen_ai.tool.call.id"] == "a"
    assert tool.attributes["forkpoint.policy.outcome"] == "ran"
    denied = spans["execute_tool current_time"]
    assert denied.attributes["forkpoint.policy.outcome"] == "denied"
    assert denied.status.status_code is StatusCode.ERROR

    # no message or tool content leaves the machine
    for span in capture.get_finished_spans():
        assert "2*3" not in str(dict(span.attributes or {}))


async def test_failed_and_crashed_runs_have_error_status(tmp_path: Path) -> None:
    failed = await record(
        tmp_path / "a",
        [ProviderError("overloaded", provider="anthropic", retryable=True, status_code=529)],
    )
    capture = InMemorySpanExporter()
    export_run(failed, exporter=capture)
    spans = {s.name: s for s in capture.get_finished_spans()}
    assert spans["chat claude-opus-5-5"].status.status_code is StatusCode.ERROR
    assert spans["chat claude-opus-5-5"].attributes["error.type"] == "529"
    assert spans["invoke_agent forkpoint"].status.status_code is StatusCode.ERROR

    crashed = await record(tmp_path / "b", [RuntimeError("bug")])
    capture = InMemorySpanExporter()
    export_run(crashed[:-1], exporter=capture)  # no run.end: interrupted
    root = next(s for s in capture.get_finished_spans() if s.name.startswith("invoke_agent"))
    assert root.attributes["forkpoint.stop_reason"] == "interrupted"
    assert root.status.status_code is StatusCode.ERROR


def test_compaction_and_fixture_runs_export() -> None:
    capture = InMemorySpanExporter()
    export_run(load("compaction"), exporter=capture)
    root = next(s for s in capture.get_finished_spans() if s.name.startswith("invoke_agent"))
    assert [e.name for e in root.events] == ["context.compaction"] * 3
    summaries = [
        s for s in capture.get_finished_spans() if s.attributes.get("forkpoint.compaction")
    ]
    assert len(summaries) == 3


def test_unaccepted_spans_raise() -> None:
    class Refusing(SpanExporter):
        def export(self, spans):  # type: ignore[no-untyped-def]
            return SpanExportResult.FAILURE

    with pytest.raises(ExportError, match="did not accept"):
        export_run(load("calculator"), exporter=Refusing())


def test_unreachable_otlp_endpoint_raises() -> None:
    with pytest.raises(ExportError):
        export_run(load("calculator"), endpoint="http://127.0.0.1:9", timeout=0.5)


def test_not_a_run_log() -> None:
    with pytest.raises(ValueError, match="not a Forkpoint run log"):
        emit_spans([], TracerProvider().get_tracer("t"))
