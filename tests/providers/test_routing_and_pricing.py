import pytest

from forkpoint.config import load_settings
from forkpoint.errors import UnknownModelError
from forkpoint.models import Usage
from forkpoint.providers import ModelRef, create_provider, parse_model
from forkpoint.providers.anthropic import AnthropicProvider
from forkpoint.providers.openai import OllamaProvider, OpenAIProvider
from forkpoint.providers.pricing import ModelPrice, cost_usd


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-opus-5-5", ModelRef("anthropic", "claude-opus-5-5")),
        ("anthropic:claude-haiku-5-5", ModelRef("anthropic", "claude-haiku-5-5")),
        ("openai:gpt-test", ModelRef("openai", "gpt-test")),
        ("ollama:llama3.2:3b", ModelRef("ollama", "llama3.2:3b")),
    ],
)
def test_parse_model(model: str, expected: ModelRef) -> None:
    assert parse_model(model) == expected


@pytest.mark.parametrize("model", ["gpt-test", "mystery:model", "openai:"])
def test_parse_model_rejects_ambiguous(model: str) -> None:
    with pytest.raises(UnknownModelError):
        parse_model(model)


def test_create_provider_routes_by_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test")
    settings = load_settings()
    assert isinstance(create_provider(parse_model("claude-opus-5-5"), settings), AnthropicProvider)
    assert isinstance(create_provider(parse_model("openai:gpt-test"), settings), OpenAIProvider)
    assert isinstance(create_provider(parse_model("ollama:llama"), settings), OllamaProvider)


def test_cost_known_unknown_local_and_override() -> None:
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    # opus 5.5: 4 + 20 + 0.20 + 4*1.25
    assert cost_usd(usage, "anthropic:claude-opus-5-5") == pytest.approx(29.2)
    assert cost_usd(usage, "openai:unknown") is None
    assert cost_usd(usage, "ollama:llama") == 0.0
    override = {"openai:gpt-x": ModelPrice(input=1, output=2)}
    # cache_read defaults to 10% of input
    assert cost_usd(usage, "openai:gpt-x", override) == pytest.approx(1 + 2 + 0.1 + 1.25)
