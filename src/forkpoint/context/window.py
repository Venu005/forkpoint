"""How big a model's context window is, and how many tokens a conversation uses."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from forkpoint.models import ProviderBlock, TextBlock, ToolCall, ToolResult

if TYPE_CHECKING:
    from collections.abc import Iterable

    from forkpoint.models import Message

# Keys are fully qualified model strings ("provider:model").
CONTEXT_WINDOWS: dict[str, int] = {
    "anthropic:claude-fable-5-2": 1_000_000,
    "anthropic:claude-opus-5-5": 1_000_000,
    "anthropic:claude-sonnet-5-5": 1_000_000,
    "anthropic:claude-haiku-5-5": 1_000_000,
    "anthropic:claude-haiku-4-5": 200_000,
}
# Used when a model isn't listed. Ollama serves small windows unless configured larger.
PROVIDER_DEFAULTS: dict[str, int] = {"anthropic": 200_000, "openai": 128_000, "ollama": 8_192}
FALLBACK_WINDOW = 128_000
CHARS_PER_TOKEN = 4
_MESSAGE_OVERHEAD = 4


def context_window(qualified_model: str, override: int | None = None) -> int:
    """The context window (tokens) for ``qualified_model``; ``override`` wins."""
    if override is not None:
        return override
    if qualified_model in CONTEXT_WINDOWS:
        return CONTEXT_WINDOWS[qualified_model]
    provider = qualified_model.partition(":")[0]
    return PROVIDER_DEFAULTS.get(provider, FALLBACK_WINDOW)


def estimate_tokens(messages: Iterable[Message]) -> int:
    """A rough token count (about 4 characters per token).

    Only used for messages the provider hasn't counted yet; real usage numbers from the
    last response cover everything before them.
    """
    chars = 0
    count = 0
    for message in messages:
        count += 1
        for block in message.content:
            if isinstance(block, TextBlock):
                chars += len(block.text)
            elif isinstance(block, ToolCall):
                chars += len(block.name) + len(json.dumps(block.arguments))
            elif isinstance(block, ToolResult):
                chars += len(block.content)
            elif isinstance(block, ProviderBlock):
                chars += len(json.dumps(block.raw))
    return chars // CHARS_PER_TOKEN + count * _MESSAGE_OVERHEAD
