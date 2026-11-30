"""A scripted provider for tests: returns queued responses and records every request."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from forkpoint.models import (
    FinishReason,
    GenerationConfig,
    Message,
    ProviderResponse,
    TextBlock,
    ToolCall,
    ToolSpec,
    Usage,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


@dataclass(frozen=True)
class FakeRequest:
    """One recorded call to :meth:`FakeProvider.complete`."""

    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]
    config: GenerationConfig


def text_response(
    text: str,
    *,
    finish_reason: FinishReason = FinishReason.END_TURN,
    usage: Usage | None = None,
) -> ProviderResponse:
    """A response holding one text block."""
    return ProviderResponse(
        message=Message(role="assistant", content=(TextBlock(text=text),)),
        finish_reason=finish_reason,
        usage=usage or Usage(),
        model="fake",
    )


def tool_response(*calls: ToolCall, usage: Usage | None = None) -> ProviderResponse:
    """A response requesting ``calls``."""
    return ProviderResponse(
        message=Message(role="assistant", content=calls),
        finish_reason=FinishReason.TOOL_USE,
        usage=usage or Usage(),
        model="fake",
    )


class FakeProvider:
    """Returns scripted responses in order; an ``Exception`` in the script is raised."""

    name = "fake"

    def __init__(self, script: Iterable[ProviderResponse | Exception]) -> None:
        """Queue ``script`` to be returned one item per call."""
        self._script = list(script)
        self.requests: list[FakeRequest] = []

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
    ) -> ProviderResponse:
        """Record the request and return (or raise) the next scripted item."""
        self.requests.append(FakeRequest(tuple(messages), tuple(tools), config))
        if not self._script:
            raise AssertionError("FakeProvider ran out of scripted responses")
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
