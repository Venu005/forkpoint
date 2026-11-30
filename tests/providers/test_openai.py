from typing import Any

import httpx2
import openai
import pytest
from openai.types.chat import ChatCompletion

from forkpoint.errors import ProviderError
from forkpoint.models import (
    FinishReason,
    GenerationConfig,
    Message,
    ProviderBlock,
    TextBlock,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from forkpoint.providers.openai import (
    OllamaProvider,
    OpenAIProvider,
    from_openai_response,
    to_openai_messages,
    to_openai_tools,
)


def completion(
    message: dict[str, Any], finish_reason: str = "stop", usage: dict[str, Any] | None = None
) -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-test",
            "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            "usage": usage
            or {
                "prompt_tokens": 120,
                "completion_tokens": 30,
                "total_tokens": 150,
                "prompt_tokens_details": {"cached_tokens": 20},
            },
        }
    )


def tool_call(arguments: str, call_id: str = "call_1") -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "calculator", "arguments": arguments},
    }


def test_response_with_text_and_tool_call() -> None:
    response = from_openai_response(
        completion(
            {"role": "assistant", "content": "Computing", "tool_calls": [tool_call('{"x": 2}')]},
            finish_reason="tool_calls",
        ),
        "openai",
    )
    assert response.message.content == (
        TextBlock(text="Computing"),
        ToolCall(id="call_1", name="calculator", arguments={"x": 2}),
    )
    assert response.finish_reason is FinishReason.TOOL_USE
    assert response.usage.input_tokens == 100  # cached tokens split out
    assert response.usage.cache_read_tokens == 20
    assert response.usage.output_tokens == 30


@pytest.mark.parametrize(
    ("arguments", "error_fragment"),
    [("{not json", "not valid JSON"), ("[1, 2]", "JSON object")],
)
def test_bad_tool_arguments_become_parse_errors(arguments: str, error_fragment: str) -> None:
    response = from_openai_response(
        completion({"role": "assistant", "tool_calls": [tool_call(arguments)]}, "tool_calls"),
        "openai",
    )
    call = response.message.tool_calls[0]
    assert call.parse_error is not None
    assert error_fragment in call.parse_error


def test_refusal_and_finish_reasons() -> None:
    refused = from_openai_response(
        completion({"role": "assistant", "content": None, "refusal": "I can't help."}), "openai"
    )
    assert refused.finish_reason is FinishReason.REFUSAL
    assert refused.message.text == "I can't help."
    truncated = from_openai_response(
        completion({"role": "assistant", "content": "partial"}, "length"), "openai"
    )
    assert truncated.finish_reason is FinishReason.MAX_TOKENS


def test_no_choices_raises() -> None:
    empty = completion({"role": "assistant", "content": "x"}).model_copy(update={"choices": []})
    with pytest.raises(ProviderError):
        from_openai_response(empty, "openai")


def test_messages_order_tool_results_first_and_drop_provider_blocks() -> None:
    assistant = Message(
        role="assistant",
        content=(
            ProviderBlock(provider="anthropic", raw={"type": "thinking"}),
            TextBlock(text="checking"),
            ToolCall(id="c1", name="calc", arguments={"x": 1}),
        ),
    )
    user = Message(
        role="user",
        content=(
            TextBlock(text="also this"),
            ToolResult(tool_call_id="c1", content="boom", is_error=True),
        ),
    )
    converted = to_openai_messages("sys", [Message.user("hi"), assistant, user])
    assert converted[0] == {"role": "system", "content": "sys"}
    assert converted[1] == {"role": "user", "content": "hi"}
    assert converted[2] == {
        "role": "assistant",
        "content": "checking",
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "calc", "arguments": '{"x": 1}'}}
        ],
    }
    assert converted[3] == {"role": "tool", "tool_call_id": "c1", "content": "ERROR: boom"}
    assert converted[4] == {"role": "user", "content": "also this"}


def test_tools_conversion() -> None:
    spec = ToolSpec(name="t", description="d", input_schema={"type": "object"})
    assert to_openai_tools([spec]) == [
        {
            "type": "function",
            "function": {"name": "t", "description": "d", "parameters": {"type": "object"}},
        }
    ]


class FakeCompletions:
    def __init__(self, result: ChatCompletion | Exception) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> ChatCompletion:
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeClient:
    def __init__(self, result: ChatCompletion | Exception) -> None:
        self.chat = type("Chat", (), {})()
        self.chat.completions = FakeCompletions(result)


async def test_openai_uses_max_completion_tokens() -> None:
    client = FakeClient(completion({"role": "assistant", "content": "ok"}))
    provider = OpenAIProvider(client=client)  # type: ignore[arg-type]
    spec = ToolSpec(name="t", description="d", input_schema={"type": "object"})
    await provider.complete([Message.user("hi")], [spec], GenerationConfig(model="gpt-test"))
    call = client.chat.completions.calls[0]
    assert call["max_completion_tokens"] == 16_000
    assert "max_tokens" not in call
    assert call["tools"][0]["function"]["name"] == "t"


async def test_ollama_uses_max_tokens_and_local_base_url() -> None:
    client = FakeClient(completion({"role": "assistant", "content": "ok"}))
    provider = OllamaProvider(client=client)  # type: ignore[arg-type]
    await provider.complete([Message.user("hi")], [], GenerationConfig(model="llama"))
    call = client.chat.completions.calls[0]
    assert call["max_tokens"] == 16_000
    assert "tools" not in call
    real = OllamaProvider(host="http://gpu:11434/")
    assert str(real._client.base_url).rstrip("/") == "http://gpu:11434/v1"


def _status_error(cls: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    request = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx2.Response(status, request=request, json={"error": {"message": "boom"}})
    return cls("boom", response=response, body=None)


@pytest.mark.parametrize(
    ("exc", "retryable"),
    [
        (_status_error(openai.AuthenticationError, 401), False),
        (_status_error(openai.RateLimitError, 429), True),
        (_status_error(openai.InternalServerError, 503), True),
        (_status_error(openai.BadRequestError, 400), False),
        (openai.APIConnectionError(request=httpx2.Request("POST", "https://x")), True),
    ],
)
async def test_errors_map_to_provider_error(exc: Exception, retryable: bool) -> None:
    provider = OpenAIProvider(client=FakeClient(exc))  # type: ignore[arg-type]
    with pytest.raises(ProviderError) as info:
        await provider.complete([Message.user("hi")], [], GenerationConfig(model="gpt-test"))
    assert info.value.retryable is retryable
