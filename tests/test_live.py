"""Real API calls. Skipped by default; run with ``uv run pytest -m live``."""

import os

import pytest

from forkpoint.config import load_settings
from forkpoint.loop import RunConfig, run_agent
from forkpoint.models import StopReason
from forkpoint.providers import create_provider, parse_model
from forkpoint.tools import ToolRegistry
from forkpoint.tools.demo import DEMO_TOOLS

pytestmark = pytest.mark.live

CASES = [
    pytest.param("claude-opus-5-5", "ANTHROPIC_API_KEY", id="anthropic"),
    pytest.param(
        os.environ.get("FORKPOINT_LIVE_OPENAI_MODEL", "openai:gpt-5"), "OPENAI_API_KEY", id="openai"
    ),
    pytest.param(
        os.environ.get("FORKPOINT_LIVE_OLLAMA_MODEL", "ollama:llama3.2"),
        "FORKPOINT_LIVE_OLLAMA",
        id="ollama",
    ),
]


@pytest.mark.parametrize(("model", "env_var"), CASES)
async def test_agent_uses_calculator(
    model: str, env_var: str, real_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    value = real_env.get(env_var)
    if not value:
        pytest.skip(f"{env_var} not set")
    if env_var != "FORKPOINT_LIVE_OLLAMA":
        monkeypatch.setenv(env_var, value)
    config = RunConfig(model=model, max_steps=6, effort="low")
    settings = load_settings()
    result = await run_agent(
        "Use the calculator tool to compute 1234 * 5678, then reply with just the number.",
        config,
        create_provider(parse_model(model), settings),
        ToolRegistry(DEMO_TOOLS),
    )
    assert result.stop_reason is StopReason.COMPLETED, result.error
    assert "7006652" in result.final_text.replace(",", "")
    assert result.steps >= 2  # it actually called the tool
