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


DEMO_REPO = Path(__file__).parents[1] / "examples" / "demo-repo"


def test_repo_mode_fixes_bug_in_copy_and_leaves_original(
    monkeypatch: pytest.MonkeyPatch, rewind_home: Path
) -> None:
    original = (DEMO_REPO / "paginate.py").read_text()
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="r", name="read_file", arguments={"path": "paginate.py"})),
            tool_response(
                ToolCall(
                    id="e",
                    name="edit_file",
                    arguments={
                        "path": "paginate.py",
                        "old_text": "start = page * per_page",
                        "new_text": "start = (page - 1) * per_page",
                    },
                )
            ),
            tool_response(
                ToolCall(
                    id="t",
                    name="run_shell",
                    arguments={"command": "python -m pytest -q -p no:cacheprovider"},
                )
            ),
            tool_response(
                ToolCall(id="p", name="run_shell", arguments={"command": "git push origin main"})
            ),
            text_response("Fixed the off-by-one in paginate()."),
        ]
    )
    use_fake(monkeypatch, provider)
    monkeypatch.setattr(cli, "_make_approver", lambda: None)
    result = runner.invoke(app, ["run", "fix the tests", "--repo", str(DEMO_REPO)])
    assert result.exit_code == 0, result.output
    assert "Working in a copy of your repo" in result.output
    assert "5 passed" in result.output  # tests ran in the sandbox copy
    assert "Blocked by policy" in result.output  # git push denied
    assert "your original repo was not modified" in result.output
    assert (DEMO_REPO / "paginate.py").read_text() == original
    copies = list((rewind_home / "sandboxes").glob("*/demo-repo/paginate.py"))
    assert len(copies) == 1
    assert "(page - 1) * per_page" in copies[0].read_text()
    # the coding prompt was used
    assert "coding agent" in (provider.requests[0].config.system or "")


def test_shell_command_needing_approval_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider(
        [
            tool_response(
                ToolCall(id="a", name="run_shell", arguments={"command": "pip --version"})
            ),
            text_response("done"),
        ]
    )
    use_fake(monkeypatch, provider)
    monkeypatch.setattr(cli, "_make_approver", cli.ConsoleApprover)
    result = runner.invoke(app, ["run", "check pip", "--repo", str(DEMO_REPO)], input="maybe\nn\n")
    assert result.exit_code == 0, result.output
    assert "run_shell needs approval" in result.output
    assert "Please answer y, n or a." in result.output
    assert "declined" in result.output


def test_custom_policy_and_budget_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    policy = tmp_path / "policy.yaml"
    policy.write_text("default: deny\n")
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="a", name="calculator", arguments={"expression": "1+1"})),
            text_response("ok"),
        ]
    )
    use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "x", "--policy", str(policy), "--max-time", "30"])
    assert result.exit_code == 0, result.output
    assert "Blocked by policy" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--sandbox", "vm"], "--sandbox must be"),
        (["--repo", "/definitely/missing"], "not a directory"),
        (["--max-cost", "1", "-m", "openai:unpriced"], "no price"),
    ],
)
def test_repo_mode_bad_options(
    args: list[str], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fake(monkeypatch, FakeProvider([]))
    result = runner.invoke(app, ["run", "hi", *args])
    assert result.exit_code == 2, result.output
    assert message in result.output


def test_bad_policy_file_exit_2(tmp_path: Path) -> None:
    bad = tmp_path / "p.yaml"
    bad.write_text("tools: [")
    result = runner.invoke(app, ["run", "hi", "--policy", str(bad)])
    assert result.exit_code == 2
    assert "not valid YAML" in result.output
