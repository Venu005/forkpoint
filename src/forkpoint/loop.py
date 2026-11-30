"""The agent loop: ask the model, run the tools it asks for, repeat until it's done.

Deliberately small and framework-free. Everything provider-specific lives behind
:class:`~forkpoint.providers.base.Provider`; everything tool-specific behind a
:class:`ToolExecutor` (a plain registry, or the policy gate wrapping one).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from pydantic import BaseModel, ConfigDict, Field

from forkpoint.config import DEFAULT_MODEL
from forkpoint.context.compaction import compact
from forkpoint.context.window import context_window, estimate_tokens
from forkpoint.errors import ProviderError
from forkpoint.models import (
    Effort,
    FinishReason,
    GenerationConfig,
    Message,
    RunResult,
    StopReason,
    Usage,
)
from forkpoint.providers import parse_model
from forkpoint.providers.pricing import cost_usd

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from forkpoint.context.compaction import CompactionResult
    from forkpoint.models import ProviderResponse, ToolCall, ToolResult, ToolSpec
    from forkpoint.providers.base import Provider
    from forkpoint.providers.pricing import ModelPrice

logger = logging.getLogger(__name__)

COMPACTION_FRACTION = 0.7


def default_compaction_decider(step: int, estimated: int, threshold: int) -> bool:
    """Compact once the estimated context reaches the threshold."""
    del step
    return estimated >= threshold


_FINISH_TO_STOP: dict[FinishReason, StopReason] = {
    FinishReason.REFUSAL: StopReason.REFUSAL,
    FinishReason.MAX_TOKENS: StopReason.MAX_TOKENS,
}


class ToolExecutor(Protocol):
    """What the loop needs from its tools."""

    def specs(self) -> list[ToolSpec]:
        """Tools offered to the model."""
        ...

    async def execute(self, call: ToolCall) -> ToolResult:
        """Run one call; tool-level failures come back as error results."""
        ...


class RunConfig(BaseModel):
    """Settings for one run. ``model`` is a full model string (see ``parse_model``).

    Budgets (``max_cost_usd``, ``max_wall_seconds``, ``max_total_tokens``) are checked
    after every step; the wall-clock budget also interrupts a step in progress.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str = DEFAULT_MODEL
    max_steps: int = Field(default=25, gt=0)
    max_tokens: int = Field(default=16_000, gt=0)
    system: str | None = None
    effort: Effort | None = "high"
    max_cost_usd: float | None = Field(default=None, gt=0)
    max_wall_seconds: float | None = Field(default=None, gt=0)
    max_total_tokens: int | None = Field(default=None, gt=0)
    compaction: bool = True
    context_window: int | None = Field(default=None, gt=0)
    compact_at_tokens: int | None = Field(default=None, gt=0)
    compact_keep_turns: int = Field(default=4, ge=0)

    def compaction_threshold(self) -> int:
        """Estimated context size (tokens) that triggers compaction: 70% of the window."""
        if self.compact_at_tokens is not None:
            return self.compact_at_tokens
        window = context_window(parse_model(self.model).qualified, self.context_window)
        return int(window * COMPACTION_FRACTION)

    def generation_config(self) -> GenerationConfig:
        """The per-request settings handed to the provider."""
        return GenerationConfig(
            model=parse_model(self.model).model,
            max_tokens=self.max_tokens,
            system=self.system,
            effort=self.effort,
        )


class LoopObserver:
    """Hooks called as a run progresses. Subclass and override what you need."""

    def on_response(self, step: int, response: ProviderResponse) -> None:
        """Called after each model response."""

    def on_tool_result(self, step: int, call: ToolCall, result: ToolResult) -> None:
        """Called after each tool call finishes."""

    def on_compaction(self, step: int, result: CompactionResult) -> None:
        """Called after older turns were replaced by a summary, just before ``step``."""


@dataclass
class _RunState:
    messages: list[Message]
    usage: Usage = field(default_factory=Usage)
    steps: int = 0
    last_text: str = ""


def check_config(config: RunConfig, pricing: Mapping[str, ModelPrice] | None = None) -> None:
    """Fail fast on settings that can't work.

    Raises:
        UnknownModelError: The model string can't be routed.
        ValueError: ``max_cost_usd`` is set but the model has no known price.
    """
    qualified_model = parse_model(config.model).qualified
    if config.max_cost_usd is not None and cost_usd(Usage(), qualified_model, pricing) is None:
        raise ValueError(
            f"max_cost_usd is set but there is no price for {qualified_model}; "
            "add one under [pricing] in config.toml"
        )


async def run_agent(
    task: str,
    config: RunConfig,
    provider: Provider,
    tools: ToolExecutor,
    *,
    pricing: Mapping[str, ModelPrice] | None = None,
    observer: LoopObserver | None = None,
    compaction_decider: Callable[[int, int, int], bool] | None = None,
) -> RunResult:
    """Run the agent on ``task`` until it finishes, fails, or hits a limit.

    ``compaction_decider`` overrides when to compact (replay uses the recorded decisions).

    Provider failures end the run with ``StopReason.ERROR``; tool failures are reported
    back to the model and the run continues.

    Raises:
        ValueError: ``max_cost_usd`` is set but the model has no known price.
    """
    check_config(config, pricing)
    qualified_model = parse_model(config.model).qualified
    state = _RunState(messages=[Message.user(task)])

    def finish(stop: StopReason, error: str | None = None) -> RunResult:
        return RunResult(
            stop_reason=stop,
            final_text=state.last_text,
            steps=state.steps,
            usage=state.usage,
            cost_usd=cost_usd(state.usage, qualified_model, pricing),
            messages=tuple(state.messages),
            error=error,
        )

    deadline = (
        asyncio.timeout(config.max_wall_seconds)
        if config.max_wall_seconds is not None
        else contextlib.nullcontext()
    )
    try:
        async with deadline:
            stop, error = await _loop(
                state,
                config=config,
                provider=provider,
                tools=tools,
                observer=observer or LoopObserver(),
                qualified_model=qualified_model,
                pricing=pricing,
                decide=compaction_decider or default_compaction_decider,
            )
    except TimeoutError:
        return finish(
            StopReason.MAX_TIME,
            error=f"stopped after {config.max_wall_seconds:g}s wall-clock budget",
        )
    return finish(stop, error)


async def _loop(
    state: _RunState,
    *,
    config: RunConfig,
    provider: Provider,
    tools: ToolExecutor,
    observer: LoopObserver,
    qualified_model: str,
    pricing: Mapping[str, ModelPrice] | None,
    decide: Callable[[int, int, int], bool],
) -> tuple[StopReason, str | None]:
    generation = config.generation_config()
    threshold = config.compaction_threshold()
    context_tokens = 0  # estimated size of the conversation the next request will send
    for step in range(1, config.max_steps + 1):
        state.steps = step
        try:
            if config.compaction and step > 1 and decide(step, context_tokens, threshold):
                compacted = await compact(
                    state.messages,
                    provider=provider,
                    generation=generation,
                    keep_turns=config.compact_keep_turns,
                    before_tokens=context_tokens,
                )
                if compacted is not None:
                    state.messages = compacted.messages
                    state.usage += compacted.usage
                    context_tokens = compacted.after_tokens
                    observer.on_compaction(step, compacted)
            response = await provider.complete(state.messages, tools.specs(), generation)
        except ProviderError as exc:
            logger.info("provider error on step %d: %s", step, exc)
            return StopReason.ERROR, str(exc)

        usage = response.usage
        # The provider counted everything it was sent plus what it wrote back.
        context_tokens = (
            usage.input_tokens
            + usage.cache_read_tokens
            + usage.cache_write_tokens
            + usage.output_tokens
        )
        state.usage += response.usage
        state.messages.append(response.message)
        state.last_text = response.message.text or state.last_text
        observer.on_response(step, response)

        calls = response.message.tool_calls
        if calls:
            results = await asyncio.gather(*(tools.execute(call) for call in calls))
            for call, result in zip(calls, results, strict=True):
                observer.on_tool_result(step, call, result)
            # All results go back in one message, matching the order of the calls.
            results_message = Message(role="user", content=tuple(results))
            state.messages.append(results_message)
            context_tokens += estimate_tokens([results_message])
        elif response.finish_reason is not FinishReason.PAUSE:
            return _FINISH_TO_STOP.get(response.finish_reason, StopReason.COMPLETED), None

        if over := _over_budget(state.usage, config, qualified_model, pricing):
            return over
    return StopReason.MAX_STEPS, None


def _over_budget(
    usage: Usage,
    config: RunConfig,
    qualified_model: str,
    pricing: Mapping[str, ModelPrice] | None,
) -> tuple[StopReason, str] | None:
    if config.max_total_tokens is not None and usage.total_tokens >= config.max_total_tokens:
        return (
            StopReason.TOKEN_BUDGET,
            f"used {usage.total_tokens:,} tokens (budget {config.max_total_tokens:,})",
        )
    if config.max_cost_usd is not None:
        spent = cost_usd(usage, qualified_model, pricing) or 0.0
        if spent >= config.max_cost_usd:
            return StopReason.MAX_COST, f"spent ${spent:.4f} (budget ${config.max_cost_usd:.2f})"
    return None
