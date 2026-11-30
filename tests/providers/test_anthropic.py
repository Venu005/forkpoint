from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types.beta import BetaMessage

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
from forkpoint.providers.anthropic import (
    FALLBACK_BETA,
    AnthropicProvider,
    from_anthropic_response,
    to_anthropic_messages,
    to_anthropic_tools,
)

THINKING = {"type": "thinking", "thinking": "", "signature": "sig-abc"}


def beta_message(content: list[dict[str, Any]], stop_reason: str = "end_turn") -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_input_tokens": 50,
                "cache_creation_input_tokens": 10,
            },
        }
    )


def test_response_maps_text_tool_use_and_keeps_thinking_opaque() -> None:
    response = from_anthropic_response(
        beta_message(
            [
                THINKING,
                {"type": "text", "text": "Let me check."},
                {"type": "tool_use", "id": "tu_1", "name": "calculator", "input": {"x": 1}},
            ],
            stop_reason="tool_use",
        )
    )
    blocks = response.message.content
    assert isinstance(blocks[0], ProviderBlock)
    assert blocks[0].raw["signature"] == "sig-abc"
    assert blocks[1] == TextBlock(text="Let me check.")
    assert blocks[2] == ToolCall(id="tu_1", name="calculator", arguments={"x": 1})
    assert response.finish_reason is FinishReason.TOOL_USE
    assert response.usage.input_tokens == 100
    assert response.usage.cache_read_tokens == 50
    assert response.usage.cache_write_tokens == 10


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("end_turn", FinishReason.END_TURN),
        ("max_tokens", FinishReason.MAX_TOKENS),
        ("refusal", FinishReason.REFUSAL),
        ("pause_turn", FinishReason.PAUSE),
        ("compaction", FinishReason.OTHER),
    ],
)
def test_finish_reason_mapping(raw: str, expected: FinishReason) -> None:
    response = from_anthropic_response(beta_message([{"type": "text", "text": "x"}], raw))
    assert response.finish_reason is expected
    assert response.raw_finish_reason == raw


def test_messages_round_trip_thinking_unchanged_and_drop_foreign_blocks() -> None:
    assistant = Message(
        role="assistant",
        content=(
            ProviderBlock(provider="anthropic", raw=THINKING),
            ProviderBlock(provider="openai", raw={"type": "custom"}),
            ToolCall(id="tu_1", name="calc", arguments={"x": 1}),
        ),
    )
    results = Message(
        role="user",
        content=(ToolResult(tool_call_id="tu_1", content="2", is_error=False),),
    )
    converted = to_anthropic_messages([Message.user("hi"), assistant, results])
    assert converted[0] == {"role": "user", "content": [{"type": "text", "text": "hi"}]}
    assert converted[1]["content"] == [
        THINKING,
        {"type": "tool_use", "id": "tu_1", "name": "calc", "input": {"x": 1}},
    ]
    assert converted[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "tu_1", "content": "2", "is_error": False}
    ]


def test_tools_conversion() -> None:
    spec = ToolSpec(name="t", description="d", input_schema={"type": "object"})
    assert to_anthropic_tools([spec]) == [
        {"name": "t", "description": "d", "input_schema": {"type": "object"}}
    ]


class FakeMessages:
    def __init__(self, result: BetaMessage | Exception) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> BetaMessage:
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeClient:
    def __init__(self, result: BetaMessage | Exception) -> None:
        self.beta = type("Beta", (), {})()
        self.beta.messages = FakeMessages(result)


def make_provider(result: BetaMessage | Exception) -> tuple[AnthropicProvider, FakeMessages]:
    client = FakeClient(result)
    provider = AnthropicProvider(client=client)  # type: ignore[arg-type]
    return provider, client.beta.messages


async def test_complete_sends_effort_system_tools_and_fallbacks() -> None:
    provider, fake = make_provider(beta_message([{"type": "text", "text": "ok"}]))
    spec = ToolSpec(name="t", description="d", input_schema={"type": "object"})
    config = GenerationConfig(model="claude-opus-5-5", system="be brief", effort="high")
    response = await provider.complete([Message.user("hi")], [spec], config)
    assert response.message.text == "ok"
    call = fake.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["system"] == "be brief"
    assert call["output_config"] == {"effort": "high"}
    assert call["betas"] == [FALLBACK_BETA]
    assert call["fallbacks"] == "default"
    assert call["tools"][0]["name"] == "t"
    assert "thinking" not in call
    assert "temperature" not in call


async def test_complete_omits_fallbacks_for_unsupported_models() -> None:
    provider, fake = make_provider(beta_message([{"type": "text", "text": "ok"}]))
    await provider.complete(
        [Message.user("hi")], [], GenerationConfig(model="claude-haiku-5-5", effort=None)
    )
    call = fake.calls[0]
    assert "fallbacks" not in call
    assert "output_config" not in call
    assert "tools" not in call


def _status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request, json={"error": {"message": "boom"}})
    return cls("boom", response=response, body=None)


@pytest.mark.parametrize(
    ("exc", "retryable", "status"),
    [
        (_status_error(anthropic.AuthenticationError, 401), False, 401),
        (_status_error(anthropic.RateLimitError, 429), True, 429),
        (_status_error(anthropic.InternalServerError, 500), True, 500),
        (_status_error(anthropic.BadRequestError, 400), False, 400),
    ],
)
async def test_errors_map_to_provider_error(exc: Exception, retryable: bool, status: int) -> None:
    provider, _ = make_provider(exc)
    with pytest.raises(ProviderError) as info:
        await provider.complete([Message.user("hi")], [], GenerationConfig(model="claude-opus-5-5"))
    assert info.value.retryable is retryable
    assert info.value.status_code == status
    assert info.value.provider == "anthropic"


async def test_connection_error_is_retryable() -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    provider, _ = make_provider(anthropic.APIConnectionError(request=request))
    with pytest.raises(ProviderError) as info:
        await provider.complete([Message.user("hi")], [], GenerationConfig(model="claude-opus-5-5"))
    assert info.value.retryable is True


async def test_missing_credentials_become_clear_provider_error() -> None:
    provider, _ = make_provider(TypeError("Could not resolve authentication method."))
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        await provider.complete([Message.user("hi")], [], GenerationConfig(model="claude-opus-5-5"))


async def test_unrelated_type_errors_propagate() -> None:
    provider, _ = make_provider(TypeError("something else"))
    with pytest.raises(TypeError, match="something else"):
        await provider.complete([Message.user("hi")], [], GenerationConfig(model="claude-opus-5-5"))
