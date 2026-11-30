"""Command-line entry point. Commands not built yet are stubs naming their milestone."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Annotated

import typer
from rich.console import Console

from rewind import __version__
from rewind.config import Settings, load_settings
from rewind.errors import ConfigError, UnknownModelError
from rewind.loop import LoopObserver, RunConfig, run_agent
from rewind.models import StopReason
from rewind.providers import create_provider, parse_model
from rewind.tools import ToolRegistry
from rewind.tools.demo import DEMO_TOOLS

if TYPE_CHECKING:
    from collections.abc import Callable

    from rewind.models import Effort, ProviderResponse, RunResult, ToolCall, ToolResult

# command name -> (help text, milestone that implements it)
STUB_COMMANDS: dict[str, tuple[str, str]] = {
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

_PREVIEW_CHARS = 200

app = typer.Typer(
    name="rewind",
    help="Rewind: a flight recorder for AI agents.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"rewind {__version__}")
        raise typer.Exit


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
        err_console.print(f"[red]Config error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW_CHARS else flat[:_PREVIEW_CHARS] + "…"


class _ConsoleObserver(LoopObserver):
    """Prints tool activity as the run goes."""

    def on_response(self, step: int, response: ProviderResponse) -> None:
        if response.message.tool_calls and response.message.text:
            console.print(f"[dim]step {step}:[/dim] {_preview(response.message.text)}")

    def on_tool_result(self, step: int, call: ToolCall, result: ToolResult) -> None:
        args = json.dumps(call.arguments, ensure_ascii=False)
        console.print(f"[cyan]→ {call.name}[/cyan]({_preview(args)})", highlight=False)
        style = "red" if result.is_error else "green"
        console.print(f"[{style}]← {_preview(result.content)}[/{style}]", highlight=False)


def _summary(result: RunResult) -> str:
    cost = f"${result.cost_usd:.4f}" if result.cost_usd is not None else "cost unknown"
    return (
        f"{result.stop_reason.value} · {result.steps} step{'s' if result.steps != 1 else ''} · "
        f"{result.usage.total_tokens:,} tokens · {cost}"
    )


@app.command()
def run(
    ctx: typer.Context,
    task: Annotated[str, typer.Argument(help="What the agent should do.")],
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="claude-*, anthropic:<id>, openai:<id> or ollama:<id>."),
    ] = None,
    max_steps: Annotated[int, typer.Option(min=1, help="Stop after this many steps.")] = 25,
    effort: Annotated[
        str | None, typer.Option(help="low | medium | high | xhigh | max (Claude only).")
    ] = "high",
    system: Annotated[str | None, typer.Option(help="System prompt.")] = None,
) -> None:
    """Run an agent on a task (demo tools for now; recording arrives in M3)."""
    settings: Settings = ctx.obj
    try:
        config = RunConfig(
            model=model or settings.default_model,
            max_steps=max_steps,
            system=system,
            effort=_parse_effort(effort),
        )
        provider = create_provider(parse_model(config.model), settings)
    except (UnknownModelError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc

    result = asyncio.run(
        run_agent(
            task,
            config,
            provider,
            ToolRegistry(DEMO_TOOLS),
            pricing=settings.pricing,
            observer=_ConsoleObserver(),
        )
    )
    if result.final_text:
        console.print(result.final_text, markup=False, highlight=False)
    if result.error:
        err_console.print(f"[red]Error:[/red] {result.error}", highlight=False)
    console.print(f"[dim]{_summary(result)}[/dim]")
    if result.stop_reason is not StopReason.COMPLETED:
        raise typer.Exit(code=1)


def _parse_effort(value: str | None) -> Effort | None:
    allowed: tuple[Effort, ...] = ("low", "medium", "high", "xhigh", "max")
    if value is None or value == "none":
        return None
    for level in allowed:
        if value == level:
            return level
    raise ValueError(f"--effort must be one of {', '.join(allowed)} or 'none', not {value!r}")


def _make_stub(name: str, milestone: str) -> Callable[[], None]:
    def stub() -> None:
        err_console.print(f"`rewind {name}` is not implemented yet (planned for {milestone}).")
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
    """Console-script entry point."""
    app()
