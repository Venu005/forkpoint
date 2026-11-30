"""The provider interface every model backend implements."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Sequence

    from forkpoint.models import GenerationConfig, Message, ProviderResponse, ToolSpec


@runtime_checkable
class Provider(Protocol):
    """An LLM backend.

    Implementations translate Forkpoint's neutral types to their SDK and back, and raise
    :class:`forkpoint.errors.ProviderError` for failures that survive the SDK's retries.
    """

    name: str

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
    ) -> ProviderResponse:
        """Send the conversation and return the model's next message."""
        ...
