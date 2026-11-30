import asyncio

import pytest

from forkpoint.errors import ProviderError
from forkpoint.loop import LoopObserver, RunConfig, run_agent
from forkpoint.models import (
    FinishReason,
    ProviderResponse,
    StopReason,
    ToolCall,
    ToolResult,
    Usage,
)
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.tools import ToolRegistry, tool

CONFIG = RunConfig(model="claude-opus-5-5", max_steps=5)
USAGE = Usage(input_tokens=1_000_000, output_tokens=0)  # $4 per call on opus 5.5


@tool
def double(x: int) -> int:
    """Double a number."""
    return x * 2


@tool
async def slow_echo(text: str) -> str:
    """Echo after a short wait."""
    await asyncio.sleep(0.05)
    return text


def registry() -> ToolRegistry:
    return ToolRegistry([double, slow_echo])


async def test_plain_answer_completes_in_one_step() -> None:
    provider = FakeProvider([text_response("Paris", usage=USAGE)])
    result = await run_agent("Capital of France?", CONFIG, provider, registry())
    assert result.stop_reason is StopReason.COMPLETED
    assert result.final_text == "Paris"
    assert result.steps == 1
    assert result.cost_usd == pytest.approx(4.0)
    assert [m.role for m in result.messages] == ["user", "assistant"]


async def test_tool_call_then_answer() -> None:
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="c1", name="double", arguments={"x": 21}), usage=USAGE),
            text_response("42", usage=USAGE),
        ]
    )
    result = await run_agent("double 21", CONFIG, provider, registry())
    assert result.stop_reason is StopReason.COMPLETED
    assert result.final_text == "42"
    assert result.steps == 2
    assert result.usage.input_tokens == 2_000_000
    # the second request saw the tool result in one user message
    second_request = provider.requests[1].messages
    assert second_request[-1].role == "user"
    assert second_request[-1].content == (ToolResult(tool_call_id="c1", content="42"),)
    # tools were offered
    assert [s.name for s in provider.requests[0].tools] == ["double", "slow_echo"]


async def test_parallel_tool_calls_run_concurrently_and_return_in_order() -> None:
    calls = [ToolCall(id=f"c{i}", name="slow_echo", arguments={"text": str(i)}) for i in range(5)]
    provider = FakeProvider([tool_response(*calls), text_response("done")])
    loop = asyncio.get_running_loop()
    start = loop.time()
    result = await run_agent("echo", CONFIG, provider, registry())
    elapsed = loop.time() - start
    assert elapsed < 0.2  # 5 x 0.05s would be 0.25s sequentially
    results = result.messages[2].content
    assert [r.content for r in results if isinstance(r, ToolResult)] == ["0", "1", "2", "3", "4"]


async def test_tool_errors_go_back_to_model_and_run_continues() -> None:
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="c1", name="missing_tool")),
            text_response("sorry"),
        ]
    )
    result = await run_agent("x", CONFIG, provider, registry())
    assert result.stop_reason is StopReason.COMPLETED
    tool_message = result.messages[2].content[0]
    assert isinstance(tool_message, ToolResult)
    assert tool_message.is_error


async def test_max_steps_stops_a_looping_agent() -> None:
    looping = [
        tool_response(ToolCall(id=f"c{i}", name="double", arguments={"x": i})) for i in range(10)
    ]
    provider = FakeProvider(looping)
    result = await run_agent(
        "loop", CONFIG.model_copy(update={"max_steps": 3}), provider, registry()
    )
    assert result.stop_reason is StopReason.MAX_STEPS
    assert result.steps == 3
    assert len(provider.requests) == 3


async def test_provider_error_ends_run_with_error() -> None:
    provider = FakeProvider([ProviderError("down", provider="fake", retryable=True)])
    result = await run_agent("x", CONFIG, provider, registry())
    assert result.stop_reason is StopReason.ERROR
    assert result.error == "down"
    assert result.steps == 1


@pytest.mark.parametrize(
    ("finish", "stop"),
    [
        (FinishReason.REFUSAL, StopReason.REFUSAL),
        (FinishReason.MAX_TOKENS, StopReason.MAX_TOKENS),
        (FinishReason.OTHER, StopReason.COMPLETED),
    ],
)
async def test_finish_reasons_map_to_stop_reasons(finish: FinishReason, stop: StopReason) -> None:
    provider = FakeProvider([text_response("partial", finish_reason=finish)])
    result = await run_agent("x", CONFIG, provider, registry())
    assert result.stop_reason is stop
    assert result.final_text == "partial"


async def test_pause_turn_resends_and_continues() -> None:
    provider = FakeProvider(
        [text_response("working...", finish_reason=FinishReason.PAUSE), text_response("done")]
    )
    result = await run_agent("x", CONFIG, provider, registry())
    assert result.stop_reason is StopReason.COMPLETED
    assert result.final_text == "done"
    assert result.steps == 2


async def test_tool_calls_run_even_if_finish_reason_says_end_turn() -> None:
    response = tool_response(ToolCall(id="c1", name="double", arguments={"x": 1}))
    odd = ProviderResponse(
        message=response.message, finish_reason=FinishReason.END_TURN, usage=Usage(), model="m"
    )
    provider = FakeProvider([odd, text_response("2")])
    result = await run_agent("x", CONFIG, provider, registry())
    assert result.final_text == "2"
    assert result.steps == 2


async def test_unknown_price_gives_none_cost_and_system_prompt_passed() -> None:
    provider = FakeProvider([text_response("hi", usage=USAGE)])
    config = RunConfig(model="openai:gpt-test", system="be terse", effort=None)
    result = await run_agent("x", config, provider, registry())
    assert result.cost_usd is None
    sent = provider.requests[0].config
    assert sent.model == "gpt-test"
    assert sent.system == "be terse"
    assert sent.effort is None


async def test_observer_sees_responses_and_tool_results() -> None:
    seen: list[str] = []

    class Recorder(LoopObserver):
        def on_response(self, step: int, response: ProviderResponse) -> None:
            seen.append(f"response:{step}")

        def on_tool_result(self, step: int, call: ToolCall, result: ToolResult) -> None:
            seen.append(f"tool:{step}:{call.name}")

    provider = FakeProvider(
        [tool_response(ToolCall(id="c1", name="double", arguments={"x": 1})), text_response("2")]
    )
    await run_agent("x", CONFIG, provider, registry(), observer=Recorder())
    assert seen == ["response:1", "tool:1:double", "response:2"]


async def test_fake_provider_raises_when_script_runs_out() -> None:
    provider = FakeProvider([])
    with pytest.raises(AssertionError, match="ran out"):
        await provider.complete([], [], CONFIG.generation_config())


class SlowProvider(FakeProvider):
    async def complete(self, messages, tools, config):  # type: ignore[no-untyped-def]
        await asyncio.sleep(5)
        return await super().complete(messages, tools, config)


def looping_script(n: int = 10) -> list[ProviderResponse]:
    return [
        tool_response(ToolCall(id=f"c{i}", name="double", arguments={"x": i}), usage=USAGE)
        for i in range(n)
    ]


async def test_cost_budget_stops_before_next_call() -> None:
    provider = FakeProvider(looping_script())
    config = CONFIG.model_copy(update={"max_cost_usd": 10.0, "max_steps": 10})
    result = await run_agent("loop", config, provider, registry())
    # $4 per step: stops once spend reaches $10, i.e. after step 3 ($12)
    assert result.stop_reason is StopReason.MAX_COST
    assert result.steps == 3
    assert result.error is not None
    assert "budget $10.00" in result.error


async def test_token_budget() -> None:
    provider = FakeProvider(looping_script())
    config = CONFIG.model_copy(update={"max_total_tokens": 1_500_000, "max_steps": 10})
    result = await run_agent("loop", config, provider, registry())
    assert result.stop_reason is StopReason.TOKEN_BUDGET
    assert result.steps == 2


async def test_wall_clock_budget_interrupts_a_slow_step() -> None:
    provider = SlowProvider([text_response("too late")])
    config = CONFIG.model_copy(update={"max_wall_seconds": 0.1})
    loop = asyncio.get_running_loop()
    start = loop.time()
    result = await run_agent("x", config, provider, registry())
    assert loop.time() - start < 2
    assert result.stop_reason is StopReason.MAX_TIME
    assert result.error is not None
    assert "0.1s" in result.error


async def test_cost_budget_requires_a_known_price() -> None:
    config = RunConfig(model="openai:unpriced", max_cost_usd=1.0)
    with pytest.raises(ValueError, match="no price"):
        await run_agent("x", config, FakeProvider([]), registry())


async def test_final_answer_wins_over_budget_on_same_step() -> None:
    provider = FakeProvider([text_response("done", usage=USAGE)])
    config = CONFIG.model_copy(update={"max_cost_usd": 1.0})
    result = await run_agent("x", config, provider, registry())
    assert result.stop_reason is StopReason.COMPLETED
