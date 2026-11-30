from pathlib import Path

import pytest

from forkpoint.context.compaction import (
    COMPACTION_CALL,
    SUMMARY_SYSTEM,
    SUMMARY_TAG,
    compact,
    render_transcript,
    split_point,
)
from forkpoint.errors import ProviderError
from forkpoint.loop import LoopObserver, RunConfig, run_agent
from forkpoint.models import (
    FinishReason,
    GenerationConfig,
    Message,
    ProviderBlock,
    ProviderResponse,
    StopReason,
    TextBlock,
    ToolCall,
    ToolResult,
    Usage,
)
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response
from forkpoint.record.events import EventType
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.fork import ForkOverrides, plan_fork, run_fork
from forkpoint.replay.replayer import replay_events
from forkpoint.tools import ToolRegistry, tool

THINKING = ProviderBlock(
    provider="anthropic", raw={"type": "thinking", "thinking": "", "signature": "s"}
)
GEN = GenerationConfig(model="claude-opus-5-5")
BIG = Usage(input_tokens=600, output_tokens=50)


def turn(i: int, thinking: bool = True) -> list[Message]:
    blocks = (THINKING,) if thinking else ()
    return [
        Message(
            role="assistant",
            content=(*blocks, ToolCall(id=f"c{i}", name="echo", arguments={"i": i})),
        ),
        Message(role="user", content=(ToolResult(tool_call_id=f"c{i}", content=f"result {i}"),)),
    ]


def history(turns: int) -> list[Message]:
    return [Message.user("the task"), *[m for i in range(turns) for m in turn(i)]]


def test_split_point() -> None:
    msgs = history(5)  # assistant turns at 1,3,5,7,9
    assert split_point(msgs, 2) == 7
    assert split_point(msgs, 5) is None
    assert split_point(msgs, 0) == len(msgs)
    assert split_point(history(1), 1) is None


def test_transcript_clips_long_results_by_lines() -> None:
    long = "\n".join(f"line {n}" for n in range(200))
    text = render_transcript(
        [Message(role="user", content=(ToolResult(tool_call_id="x", content=long, is_error=True),))]
    )
    assert text.startswith("[tool error] line 0")
    assert "[... 150 lines omitted ...]" in text
    assert text.endswith("line 199")


class SummaryProvider(FakeProvider):
    def __init__(self, summary: str = "did 3 things") -> None:
        super().__init__([text_response(summary, usage=Usage(input_tokens=100, output_tokens=20))])
        self.flag_seen: list[bool] = []

    async def complete(self, messages, tools, config):  # type: ignore[no-untyped-def]
        self.flag_seen.append(COMPACTION_CALL.get())
        return await super().complete(messages, tools, config)


async def test_compact_builds_summary_head_and_strips_reasoning_from_kept_turns() -> None:
    provider = SummaryProvider()
    result = await compact(
        history(5), provider=provider, generation=GEN, keep_turns=2, before_tokens=900
    )
    assert result is not None
    assert provider.flag_seen == [True]
    request = provider.requests[0]
    assert request.config.system == SUMMARY_SYSTEM
    assert request.tools == ()
    assert "result 0" in request.messages[0].text  # older turns go to the summarizer
    assert "result 4" not in request.messages[0].text  # kept turns don't

    head, *tail = result.messages
    assert head.content[0] == TextBlock(text="the task")
    assert f"<{SUMMARY_TAG}>\ndid 3 things" in head.text
    assert len(tail) == 4
    assert not any(isinstance(b, ProviderBlock) for m in result.messages for b in m.content)
    assert (result.removed_messages, result.kept_messages, result.before_tokens) == (6, 4, 900)
    assert result.usage.input_tokens == 100
    assert COMPACTION_CALL.get() is False


async def test_second_compaction_keeps_original_task_and_folds_old_summary() -> None:
    first = await compact(
        history(5),
        provider=SummaryProvider("first summary"),
        generation=GEN,
        keep_turns=1,
        before_tokens=0,
    )
    assert first is not None
    longer = [*first.messages, *turn(10), *turn(11)]
    provider = SummaryProvider("second summary")
    second = await compact(longer, provider=provider, generation=GEN, keep_turns=1, before_tokens=0)
    assert second is not None
    assert "first summary" in provider.requests[0].messages[0].text
    assert second.messages[0].content[0] == TextBlock(text="the task")
    assert "second summary" in second.messages[0].text
    assert "first summary" not in second.messages[0].text


async def test_assistant_turn_with_only_reasoning_is_dropped() -> None:
    msgs = [*history(3), Message(role="assistant", content=(THINKING,))]
    result = await compact(
        msgs, provider=SummaryProvider(), generation=GEN, keep_turns=1, before_tokens=0
    )
    assert result is not None
    assert all(m.content for m in result.messages)


@tool
def echo(i: int) -> str:
    """Echo a number."""
    return f"result {i}"


def looping(n: int, finish: str = "done") -> list[ProviderResponse]:
    script: list[ProviderResponse] = []
    for i in range(n):
        script.append(
            ProviderResponse(
                message=Message(
                    role="assistant",
                    content=(THINKING, ToolCall(id=f"c{i}", name="echo", arguments={"i": i})),
                ),
                finish_reason=FinishReason.TOOL_USE,
                usage=BIG,
                model="fake",
            )
        )
    script.append(text_response(finish, usage=BIG))
    return script


CONFIG = RunConfig(
    model="claude-opus-5-5", max_steps=20, compact_at_tokens=500, compact_keep_turns=1
)


def interleave(script: list[ProviderResponse], summaries_at: set[int]) -> list[ProviderResponse]:
    """Insert summary responses before the given 1-based steps."""
    out: list[ProviderResponse] = []
    for index, response in enumerate(script, start=1):
        if index in summaries_at:
            out.append(
                text_response(
                    f"summary before step {index}", usage=Usage(input_tokens=10, output_tokens=5)
                )
            )
        out.append(response)
    return out


async def test_loop_compacts_when_threshold_reached_and_never_resends_old_reasoning() -> None:
    seen: list[tuple[int, int]] = []

    class Watch(LoopObserver):
        def on_compaction(self, step, result):  # type: ignore[no-untyped-def]
            seen.append((step, result.removed_messages))

    # step 2: only one assistant turn -> nothing to drop; step 3 onward: compact each step
    provider = FakeProvider(interleave(looping(3), {3, 4}))
    result = await run_agent("the task", CONFIG, provider, ToolRegistry([echo]), observer=Watch())
    assert result.stop_reason is StopReason.COMPLETED
    assert result.steps == 4
    assert [s for s, _ in seen] == [3, 4]
    # every request after a compaction carries no reasoning block from before it
    main_requests = [r for r in provider.requests if r.config.system != SUMMARY_SYSTEM]
    for request in main_requests[2:]:
        blocks = [b for m in request.messages[:-2] for b in m.content]
        assert not any(isinstance(b, ProviderBlock) for b in blocks)
    assert result.usage.input_tokens == 600 * 4 + 10 * 2  # summary usage counted


async def test_compaction_disabled_or_below_threshold() -> None:
    for config in (
        CONFIG.model_copy(update={"compaction": False}),
        CONFIG.model_copy(update={"compact_at_tokens": 10**9}),
    ):
        provider = FakeProvider(looping(3))
        result = await run_agent("t", config, provider, ToolRegistry([echo]))
        assert result.stop_reason is StopReason.COMPLETED
        assert all(r.config.system != SUMMARY_SYSTEM for r in provider.requests)


async def test_summary_failure_ends_run_with_error() -> None:
    provider = FakeProvider(
        [*looping(2)[:2], ProviderError("overloaded", provider="fake", retryable=True)]
    )
    result = await run_agent("t", CONFIG, provider, ToolRegistry([echo]))
    assert result.stop_reason is StopReason.ERROR
    assert result.error == "overloaded"


def test_threshold_defaults_to_70_percent_of_window() -> None:
    assert RunConfig(model="claude-opus-5-5").compaction_threshold() == 700_000
    assert RunConfig(model="ollama:llama3").compaction_threshold() == int(8192 * 0.7)
    assert RunConfig(model="openai:x", context_window=10_000).compaction_threshold() == 7_000


async def test_compacted_run_is_recorded_and_replays_and_forks(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "home")
    gate = GuardedTools(ToolRegistry([echo]), Policy.from_yaml("default: allow\n"))
    run_id, _ = await run_recorded(
        "the task",
        CONFIG,
        FakeProvider(interleave(looping(3), {3, 4})),
        gate,
        store=store,
        redactor=Redactor(),
        gate=gate,
    )
    events = store.read_events(run_id)
    purposes = [e.payload.get("purpose") for e in events if e.type is EventType.LLM_REQUEST]
    assert purposes == [None, None, "compaction", None, "compaction", None]
    compactions = [e for e in events if e.type is EventType.CONTEXT_COMPACTION]
    assert [c.payload["before_step"] for c in compactions] == [3, 4]
    assert compactions[0].payload["summary"] == "summary before step 3"
    resets = [e for e in events if e.type is EventType.LLM_REQUEST and e.payload.get("reset")]
    assert len(resets) == 2
    assert store.get_run(run_id).steps == 4

    cassette = Cassette.from_events(events)
    assert len(cassette.steps) == 4
    assert len(cassette.compactions) == 2
    assert cassette.compaction_steps == {3, 4}

    report = await replay_events(events)
    assert report.identical, report.mismatch
    assert report.summary == "identical: 4 steps, 0 model calls"

    # fork at step 4: step 3's compaction comes from the recording, step 4's is live
    live = FakeProvider([text_response("live summary"), text_response("forked end")])
    plan = plan_fork(cassette, 4, ForkOverrides())
    fork_id, result = await run_fork(
        plan, store=store, provider=live, tools=gate, redactor=Redactor(), workspace=None
    )
    assert result.final_text == "forked end"
    assert live.requests[0].config.system == SUMMARY_SYSTEM
    assert (await replay_events(store.read_events(fork_id))).identical


async def test_replay_detects_unrecorded_compaction(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "home")
    gate = GuardedTools(ToolRegistry([echo]), Policy.from_yaml("default: allow\n"))
    run_id, _ = await run_recorded(
        "the task",
        CONFIG,
        FakeProvider(interleave(looping(3), {3, 4})),
        gate,
        store=store,
        redactor=Redactor(),
        gate=gate,
    )
    events = [
        e
        for e in store.read_events(run_id)
        if not (e.type is EventType.LLM_REQUEST and e.payload.get("purpose"))
    ]
    report = await replay_events(events)
    assert not report.identical
    assert "isn't in the recording" in (report.mismatch or "")


@pytest.mark.parametrize("keep", [0, 1])
async def test_keep_zero_turns_is_valid(keep: int) -> None:
    result = await compact(
        history(3), provider=SummaryProvider(), generation=GEN, keep_turns=keep, before_tokens=0
    )
    assert result is not None
    assert result.messages[0].role == "user"
