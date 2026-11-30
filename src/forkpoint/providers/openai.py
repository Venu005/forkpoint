"""OpenAI provider (Chat Completions) and Ollama, which serves the same API locally.

Chat Completions is used rather than newer OpenAI-only APIs because Ollama and most
self-hosted servers speak it, so one translation layer covers all of them.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, cast

import openai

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

    from openai.types.chat import (
        ChatCompletion,
        ChatCompletionMessageParam,
        ChatCompletionToolParam,
    )

    from forkpoint.models import GenerationConfig, ToolSpec

_FINISH_REASONS: dict[str, FinishReason] = {
    "stop": FinishReason.END_TURN,
    "tool_calls": FinishReason.TOOL_USE,
    "function_call": FinishReason.TOOL_USE,
    "length": FinishReason.MAX_TOKENS,
    "content_filter": FinishReason.REFUSAL,
}


def to_openai_messages(system: str | None, messages: Sequence[Message]) -> list[dict[str, Any]]:
    """Convert neutral messages to Chat Completions messages.

    Tool results become ``role="tool"`` messages placed before any user text from the
    same turn, because the API requires them directly after the assistant's tool calls.
    Provider blocks are dropped: they belong to other providers.
    """
    converted: list[dict[str, Any]] = []
    if system:
        converted.append({"role": "system", "content": system})
    for message in messages:
        if message.role == "user":
            for block in message.content:
                if isinstance(block, ToolResult):
                    content = f"ERROR: {block.content}" if block.is_error else block.content
                    converted.append(
                        {"role": "tool", "tool_call_id": block.tool_call_id, "content": content}
                    )
            if message.text:
                converted.append({"role": "user", "content": message.text})
            continue

        assistant: dict[str, Any] = {"role": "assistant", "content": message.text or None}
        if message.tool_calls:
            assistant["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
                for call in message.tool_calls
            ]
        converted.append(assistant)
    return converted


def to_openai_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """Convert tool specs to Chat Completions function tools."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            },
        }
        for t in tools
    ]


def _parse_tool_call(call_id: str, name: str, arguments: str) -> ToolCall:
    try:
        parsed = json.loads(arguments or "{}")
    except json.JSONDecodeError as exc:
        return ToolCall(id=call_id, name=name, parse_error=f"arguments are not valid JSON: {exc}")
    if not isinstance(parsed, dict):
        return ToolCall(id=call_id, name=name, parse_error="arguments must be a JSON object")
    return ToolCall(id=call_id, name=name, arguments=parsed)


def from_openai_response(response: ChatCompletion, provider: str) -> ProviderResponse:
    """Convert a Chat Completions response to a neutral :class:`ProviderResponse`."""
    if not response.choices:
        raise ProviderError("response contained no choices", provider=provider, retryable=True)
    choice = response.choices[0]
    msg = choice.message

    content: list[ContentBlock] = []
    if msg.content:
        content.append(TextBlock(text=msg.content))
    for call in msg.tool_calls or []:
        if call.type == "function":
            content.append(_parse_tool_call(call.id, call.function.name, call.function.arguments))
        else:
            content.append(ProviderBlock(provider=provider, raw=call.to_dict()))

    finish = _FINISH_REASONS.get(choice.finish_reason, FinishReason.OTHER)
    if msg.refusal:
        content.append(TextBlock(text=msg.refusal))
        finish = FinishReason.REFUSAL

    usage = Usage()
    if response.usage:
        details = response.usage.prompt_tokens_details
        cached = (details.cached_tokens or 0) if details else 0
        usage = Usage(
            input_tokens=response.usage.prompt_tokens - cached,
            output_tokens=response.usage.completion_tokens,
            cache_read_tokens=cached,
        )

    return ProviderResponse(
        message=Message(role="assistant", content=tuple(content)),
        finish_reason=finish,
        usage=usage,
        model=response.model,
        raw_finish_reason=choice.finish_reason,
    )


def _to_provider_error(exc: openai.OpenAIError, provider: str) -> ProviderError:
    if isinstance(exc, openai.AuthenticationError):
        return ProviderError(
            f"{provider} rejected the credentials (check OPENAI_API_KEY).",
            provider=provider,
            retryable=False,
            status_code=exc.status_code,
        )
    if isinstance(exc, openai.RateLimitError):
        return ProviderError(
            f"Rate limited by {provider}: {exc.message}",
            provider=provider,
            retryable=True,
            status_code=exc.status_code,
        )
    if isinstance(exc, openai.APIStatusError):
        return ProviderError(
            f"{provider} API error {exc.status_code}: {exc.message}",
            provider=provider,
            retryable=exc.status_code >= 500,
            status_code=exc.status_code,
        )
    if isinstance(exc, openai.APIConnectionError):
        return ProviderError(
            f"Could not reach {provider}: {exc}", provider=provider, retryable=True
        )
    return ProviderError(f"{provider} SDK error: {exc}", provider=provider, retryable=False)


class OpenAIProvider:
    """OpenAI (or any Chat Completions compatible server)."""

    name = "openai"
    _token_param = "max_completion_tokens"  # noqa: S105 - parameter name, not a secret

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        max_retries: int = 5,
        client: openai.AsyncOpenAI | None = None,
    ) -> None:
        """Create the provider.

        Args:
            api_key: Explicit key; ``None`` lets the SDK read ``OPENAI_API_KEY``.
            base_url: Alternative endpoint for compatible servers.
            max_retries: SDK retry budget for retryable failures.
            client: Pre-built client, mainly for tests.
        """
        self._client = client or openai.AsyncOpenAI(
            api_key=api_key, base_url=base_url, max_retries=max_retries
        )

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
    ) -> ProviderResponse:
        """Send the conversation and return the model's next message."""
        kwargs: dict[str, Any] = {self._token_param: config.max_tokens}
        if tools:
            kwargs["tools"] = cast("list[ChatCompletionToolParam]", to_openai_tools(tools))
        try:
            response = await self._client.chat.completions.create(
                model=config.model,
                messages=cast(
                    "list[ChatCompletionMessageParam]",
                    to_openai_messages(config.system, messages),
                ),
                **kwargs,
            )
        except openai.OpenAIError as exc:
            raise _to_provider_error(exc, self.name) from exc
        return from_openai_response(response, self.name)


class OllamaProvider(OpenAIProvider):
    """Local models served by Ollama's OpenAI-compatible endpoint."""

    name = "ollama"
    _token_param = "max_tokens"  # noqa: S105 - parameter name, not a secret

    def __init__(
        self,
        *,
        host: str = "http://localhost:11434",
        max_retries: int = 2,
        client: openai.AsyncOpenAI | None = None,
    ) -> None:
        """Create the provider for the Ollama server at ``host``."""
        super().__init__(
            api_key="ollama",  # required by the SDK, ignored by Ollama
            base_url=f"{host.rstrip('/')}/v1",
            max_retries=max_retries,
            client=client,
        )
