"""Anthropic (Claude) provider using the official ``anthropic`` SDK.

Notes on current Claude models that shape this module:

* Thinking blocks (and any other block type we don't interpret) are kept as
  :class:`~forkpoint.models.ProviderBlock` and sent back unchanged on the next request,
  as the API requires for multi-turn tool use.
* The ``thinking`` parameter is omitted: current models think adaptively by default.
  Depth is controlled with ``output_config.effort``.
* On models that support it, server-side refusal fallbacks are enabled
  (``fallbacks="default"``) so a declined request is retried on another model in the
  same call instead of simply stopping.
* The SDK already retries 408/409/429/5xx and connection errors with backoff; this
  module only configures how many times and maps the final failure to ``ProviderError``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import anthropic

from forkpoint.errors import ProviderError
from forkpoint.models import (
    ContentBlock,
    FinishReason,
    Message,
    ProviderBlock,
    ProviderResponse,
    TextBlock,
    ToolCall,
    ToolResult,
    Usage,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from anthropic.types.beta import BetaMessage, BetaMessageParam, BetaToolParam

    from forkpoint.models import GenerationConfig, ToolSpec

PROVIDER = "anthropic"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept the server-side ``fallbacks`` parameter.
FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)

_FINISH_REASONS: dict[str, FinishReason] = {
    "end_turn": FinishReason.END_TURN,
    "stop_sequence": FinishReason.END_TURN,
    "tool_use": FinishReason.TOOL_USE,
    "max_tokens": FinishReason.MAX_TOKENS,
    "model_context_window_exceeded": FinishReason.MAX_TOKENS,
    "refusal": FinishReason.REFUSAL,
    "pause_turn": FinishReason.PAUSE,
}


def to_anthropic_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
    """Convert neutral messages to Messages API params.

    Provider blocks from other providers are dropped; Anthropic ones are sent back as-is.
    """
    converted: list[dict[str, Any]] = []
    for message in messages:
        blocks: list[dict[str, Any]] = []
        for block in message.content:
            match block:
                case TextBlock(text=text):
                    blocks.append({"type": "text", "text": text})
                case ToolCall(id=call_id, name=name, arguments=arguments):
                    blocks.append(
                        {"type": "tool_use", "id": call_id, "name": name, "input": arguments}
                    )
                case ToolResult(tool_call_id=call_id, content=content, is_error=is_error):
                    blocks.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call_id,
                            "content": content,
                            "is_error": is_error,
                        }
                    )
                case ProviderBlock(provider=provider, raw=raw) if provider == PROVIDER:
                    blocks.append(raw)
                case ProviderBlock():
                    continue
        converted.append({"role": message.role, "content": blocks})
    return converted


def to_anthropic_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """Convert tool specs to Messages API tool definitions."""
    return [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema}
        for t in tools
    ]


def from_anthropic_response(response: BetaMessage) -> ProviderResponse:
    """Convert an SDK response to a neutral :class:`ProviderResponse`."""
    content: list[ContentBlock] = []
    for block in response.content:
        if block.type == "text":
            content.append(TextBlock(text=block.text))
        elif block.type == "tool_use":
            content.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input)))
        else:
            # thinking, redacted thinking, fallback markers, server-tool blocks, ...
            content.append(ProviderBlock(provider=PROVIDER, raw=block.to_dict(exclude_unset=False)))

    usage = response.usage
    raw_reason = response.stop_reason
    return ProviderResponse(
        message=Message(role="assistant", content=tuple(content)),
        finish_reason=_FINISH_REASONS.get(raw_reason or "", FinishReason.OTHER),
        usage=Usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
        ),
        model=response.model,
        raw_finish_reason=raw_reason,
    )


def _to_provider_error(exc: anthropic.AnthropicError) -> ProviderError:
    """Map a final SDK failure (after retries) to :class:`ProviderError`."""
    if isinstance(exc, anthropic.AuthenticationError):
        return ProviderError(
            "Anthropic rejected the credentials. Set ANTHROPIC_API_KEY or run `ant auth login`.",
            provider=PROVIDER,
            retryable=False,
            status_code=exc.status_code,
        )
    if isinstance(exc, anthropic.RateLimitError):
        return ProviderError(
            f"Rate limited by Anthropic: {exc.message}",
            provider=PROVIDER,
            retryable=True,
            status_code=exc.status_code,
        )
    if isinstance(exc, anthropic.APIStatusError):
        return ProviderError(
            f"Anthropic API error {exc.status_code}: {exc.message}",
            provider=PROVIDER,
            retryable=exc.status_code >= 500,
            status_code=exc.status_code,
        )
    if isinstance(exc, anthropic.APIConnectionError):
        return ProviderError(f"Could not reach Anthropic: {exc}", provider=PROVIDER, retryable=True)
    return ProviderError(f"Anthropic SDK error: {exc}", provider=PROVIDER, retryable=False)


class AnthropicProvider:
    """Claude models through the Messages API."""

    name = PROVIDER

    def __init__(
        self,
        *,
        api_key: str | None = None,
        max_retries: int = 5,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        """Create the provider.

        Args:
            api_key: Explicit key. When ``None`` the SDK resolves credentials itself
                (``ANTHROPIC_API_KEY``, ``ant auth login`` profiles, ...).
            max_retries: SDK retry budget for retryable failures.
            client: Pre-built client, mainly for tests.
        """
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, max_retries=max_retries)

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
    ) -> ProviderResponse:
        """Send the conversation to Claude and return its next message."""
        kwargs: dict[str, Any] = {}
        if config.system:
            kwargs["system"] = config.system
        if tools:
            kwargs["tools"] = cast("list[BetaToolParam]", to_anthropic_tools(tools))
        if config.effort:
            kwargs["output_config"] = {"effort": config.effort}
        if config.model in FALLBACK_MODELS:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        try:
            response = await self._client.beta.messages.create(
                model=config.model,
                max_tokens=config.max_tokens,
                messages=cast("list[BetaMessageParam]", to_anthropic_messages(messages)),
                **kwargs,
            )
        except anthropic.AnthropicError as exc:
            raise _to_provider_error(exc) from exc
        except TypeError as exc:
            # The SDK raises TypeError when it finds no credentials at all.
            if "authentication" not in str(exc).lower():
                raise
            raise ProviderError(
                "No Anthropic credentials found. Set ANTHROPIC_API_KEY or run `ant auth login`.",
                provider=PROVIDER,
                retryable=False,
            ) from exc
        return from_anthropic_response(response)
