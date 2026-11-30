from pathlib import Path

import pytest
from typer.testing import CliRunner

from rewind import __version__
from rewind.cli import STUB_COMMANDS, app

runner = CliRunner()

V1_COMMANDS = ["run", "runs", "show", "replay", "fork", "diff", "eval", "export", "mcp", "ui"]


def test_stub_list_matches_spec() -> None:
    assert list(STUB_COMMANDS) == V1_COMMANDS


def test_help_lists_all_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in V1_COMMANDS:
        assert name in result.output


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"rewind {__version__}"


@pytest.mark.parametrize("command", V1_COMMANDS)
def test_stub_commands_not_implemented(command: str) -> None:
    result = runner.invoke(app, [command])
    assert result.exit_code == 1
    assert "not implemented yet" in result.output


def test_stub_accepts_future_arguments() -> None:
    result = runner.invoke(app, ["run", "fix the tests", "--repo", "./demo"])
    assert result.exit_code == 1
    assert "not implemented yet" in result.output


def test_bad_config_is_one_line_error(rewind_home: Path) -> None:
    rewind_home.mkdir(parents=True)
    (rewind_home / "config.toml").write_text("default_model = \n")
    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 2
    assert "config error" in result.output.lower()
    assert "Traceback" not in result.output
