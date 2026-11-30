"""The agent loop: ask the model, run the tools it asks for, repeat until it's done.

Deliberately small and framework-free. Everything provider-specific lives behind
:class:`~rewind.providers.base.Provider`; everything tool-specific behind
:class:`~rewind.tools.ToolRegistry`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from rewind.config import DEFAULT_MODEL
from rewind.errors import ProviderError
from rewind.models import (
    Effort,
    FinishReason,
    GenerationConfig,
    Message,
    RunResult,
    StopReason,
    Usage,
)
from rewind.providers import parse_model
from rewind.providers.pricing import cost_usd

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rewind.models import ProviderResponse, ToolCall, ToolResult
    from rewind.providers.base import Provider
    from rewind.providers.pricing import ModelPrice
    from rewind.tools import ToolRegistry

logger = logging.getLogger(__name__)

_FINISH_TO_STOP: dict[FinishReason, StopReason] = {
    FinishReason.REFUSAL: StopReason.REFUSAL,
    FinishReason.MAX_TOKENS: StopReason.MAX_TOKENS,
}


class RunConfig(BaseModel):
    """Settings for one run. ``model`` is a full model string (see ``parse_model``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str = DEFAULT_MODEL
    max_steps: int = Field(default=25, gt=0)
    max_tokens: int = Field(default=16_000, gt=0)
    system: str | None = None
    effort: Effort | None = "high"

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


async def run_agent(
    task: str,
    config: RunConfig,
    provider: Provider,
    tools: ToolRegistry,
    *,
    pricing: Mapping[str, ModelPrice] | None = None,
    observer: LoopObserver | None = None,
) -> RunResult:
    """Run the agent on ``task`` until it finishes, fails or hits ``max_steps``.

    Provider failures end the run with ``StopReason.ERROR``; tool failures are reported
    back to the model and the run continues.
    """
    observer = observer or LoopObserver()
    generation = config.generation_config()
    qualified_model = parse_model(config.model).qualified
    messages: list[Message] = [Message.user(task)]
    usage = Usage()
    last_text = ""

    def finish(stop: StopReason, steps: int, error: str | None = None) -> RunResult:
        return RunResult(
            stop_reason=stop,
            final_text=last_text,
            steps=steps,
            usage=usage,
            cost_usd=cost_usd(usage, qualified_model, pricing),
            messages=tuple(messages),
            error=error,
        )

    for step in range(1, config.max_steps + 1):
        try:
            response = await provider.complete(messages, tools.specs(), generation)
        except ProviderError as exc:
            logger.info("provider error on step %d: %s", step, exc)
            return finish(StopReason.ERROR, step, error=str(exc))

        usage += response.usage
        messages.append(response.message)
        last_text = response.message.text or last_text
        observer.on_response(step, response)

        calls = response.message.tool_calls
        if calls:
            results = await asyncio.gather(*(tools.execute(call) for call in calls))
            for call, result in zip(calls, results, strict=True):
                observer.on_tool_result(step, call, result)
            # All results go back in one message, matching the order of the calls.
            messages.append(Message(role="user", content=tuple(results)))
            continue
        if response.finish_reason is FinishReason.PAUSE:
            continue
        return finish(_FINISH_TO_STOP.get(response.finish_reason, StopReason.COMPLETED), step)

    return finish(StopReason.MAX_STEPS, config.max_steps)
