from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from rewind import __version__, cli
from rewind.cli import STUB_COMMANDS, app
from rewind.errors import ProviderError
from rewind.models import ToolCall
from rewind.providers.fake import FakeProvider, text_response, tool_response

runner = CliRunner()

V1_COMMANDS = ["run", "runs", "show", "replay", "fork", "diff", "eval", "export", "mcp", "ui"]


def test_stub_list_matches_spec() -> None:
    assert ["run", *STUB_COMMANDS] == V1_COMMANDS


def test_help_lists_all_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in V1_COMMANDS:
        assert name in result.output


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"rewind {__version__}"


@pytest.mark.parametrize("command", list(STUB_COMMANDS))
def test_stub_commands_not_implemented(command: str) -> None:
    result = runner.invoke(app, [command])
    assert result.exit_code == 1
    assert "not implemented yet" in result.output


def test_stub_accepts_future_arguments() -> None:
    result = runner.invoke(app, ["fork", "run-1", "--at", "3"])
    assert result.exit_code == 1
    assert "not implemented yet" in result.output


def test_bad_config_is_one_line_error(rewind_home: Path) -> None:
    rewind_home.mkdir(parents=True)
    (rewind_home / "config.toml").write_text("default_model = \n")
    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 2
    assert "config error" in result.output.lower()
    assert "Traceback" not in result.output


def use_fake(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> list[Any]:
    refs: list[Any] = []

    def fake_create(ref: Any, settings: Any) -> FakeProvider:
        refs.append(ref)
        return provider

    monkeypatch.setattr(cli, "create_provider", fake_create)
    return refs


def test_run_prints_tool_activity_answer_and_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="c1", name="calculator", arguments={"expression": "6*7"})),
            text_response("The answer is 42."),
        ]
    )
    refs = use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "what is 6*7?"])
    assert result.exit_code == 0, result.output
    assert "→ calculator" in result.output
    assert "← 42" in result.output
    assert "The answer is 42." in result.output
    assert "completed · 2 steps" in result.output
    assert refs[0].model == "claude-opus-5-5"  # default model
    assert provider.requests[0].config.effort == "high"


def test_run_options_reach_the_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider([text_response("hi")])
    refs = use_fake(monkeypatch, provider)
    result = runner.invoke(
        app,
        [
            "run",
            "hi",
            "-m",
            "ollama:llama3",
            "--effort",
            "none",
            "--system",
            "terse",
            "--max-steps",
            "3",
        ],
    )
    assert result.exit_code == 0, result.output
    assert refs[0].provider == "ollama"
    sent = provider.requests[0].config
    assert (sent.model, sent.effort, sent.system) == ("llama3", None, "terse")
    assert "$0.0000" in result.output  # local models are free


def test_run_failure_exits_1_with_error(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(monkeypatch, FakeProvider([ProviderError("no key", provider="x", retryable=False)]))
    result = runner.invoke(app, ["run", "hi"])
    assert result.exit_code == 1
    assert "no key" in result.output
    assert "error" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [(["-m", "gpt-test"], "Prefix it"), (["--effort", "extreme"], "--effort must be")],
)
def test_run_bad_options_exit_2(args: list[str], message: str) -> None:
    result = runner.invoke(app, ["run", "hi", *args])
    assert result.exit_code == 2
    assert message in result.output
