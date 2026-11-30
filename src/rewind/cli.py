"""Command-line entry point. Commands are stubs until their milestone lands."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import typer

from rewind import __version__
from rewind.config import ConfigError, load_settings

# command name -> (help text, milestone that implements it)
STUB_COMMANDS: dict[str, tuple[str, str]] = {
    "run": ("Run an agent on a task and record it.", "M1"),
    "runs": ("List recorded runs.", "M3"),
    "show": ("Show a run step by step.", "M3"),
    "replay": ("Replay a recorded run exactly, with no LLM calls.", "M4"),
    "fork": ("Re-run a recorded run from step N with changes.", "M4"),
    "diff": ("Compare two runs and show where they diverge.", "M4"),
    "eval": ("Run an eval suite and report pass rates.", "M6"),
    "export": ("Export a run as JSONL or OTLP.", "M3"),
    "mcp": ("Serve recorded runs over MCP.", "M7"),
    "ui": ("Open the web trace viewer.", "M8"),
}

app = typer.Typer(
    name="rewind",
    help="Rewind: a flight recorder for AI agents.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"rewind {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True, help="Show version."),
    ] = False,
) -> None:
    try:
        ctx.obj = load_settings()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2) from exc


def _make_stub(name: str, milestone: str) -> Callable[[], None]:
    def stub() -> None:
        typer.echo(f"`rewind {name}` is not implemented yet (planned for {milestone}).", err=True)
        raise typer.Exit(code=1)

    stub.__name__ = f"{name}_stub"
    return stub


for _name, (_help, _milestone) in STUB_COMMANDS.items():
    app.command(
        name=_name,
        help=_help,
        context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    )(_make_stub(_name, _milestone))


def main() -> None:
    app()
