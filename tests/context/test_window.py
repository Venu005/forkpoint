from forkpoint.context.window import context_window, estimate_tokens
from forkpoint.models import Message, ProviderBlock, TextBlock, ToolCall, ToolResult


def test_context_window_lookup() -> None:
    assert context_window("anthropic:claude-opus-5-5") == 1_000_000
    assert context_window("anthropic:claude-unknown") == 200_000
    assert context_window("openai:gpt-x") == 128_000
    assert context_window("ollama:llama3") == 8_192
    assert context_window("mystery:model") == 128_000
    assert context_window("anthropic:claude-opus-5-5", override=50_000) == 50_000


def test_estimate_tokens_counts_every_block_kind() -> None:
    assert estimate_tokens([Message.user("x" * 400)]) == 100 + 4
    mixed = Message(
        role="assistant",
        content=(
            TextBlock(text="a" * 40),
            ToolCall(id="c", name="tool", arguments={"k": "v"}),
            ProviderBlock(provider="anthropic", raw={"type": "thinking"}),
        ),
    )
    results = Message(role="user", content=(ToolResult(tool_call_id="c", content="r" * 80),))
    assert estimate_tokens([mixed, results]) > estimate_tokens([results])
    assert estimate_tokens([]) == 0
