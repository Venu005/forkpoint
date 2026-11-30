"""Command-line entry point. Commands not built yet are stubs naming their milestone."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast, get_args

import typer
from rich.console import Console
from rich.panel import Panel

from rewind import __version__
from rewind.config import Settings, load_settings
from rewind.context.memory import load_project_notes, with_project_notes
from rewind.errors import ConfigError, RewindError, UnknownModelError
from rewind.loop import LoopObserver, RunConfig, check_config, run_agent
from rewind.models import Effort, StopReason
from rewind.policy import Approval, Approver, GuardedTools, Policy
from rewind.prompts import load_prompt
from rewind.providers import create_provider, parse_model
from rewind.record.recorder import run_recorded
from rewind.record.redact import Redactor
from rewind.record.store import RunNotFoundError, RunStore
from rewind.record.view import render_diff, render_run, runs_table
from rewind.replay.cassette import Cassette
from rewind.replay.diff import diff_runs
from rewind.replay.fork import (
    ForkError,
    ForkOverrides,
    ForkPlan,
    plan_fork,
    resolve_source,
    restore_workspace,
    run_fork,
)
from rewind.replay.replayer import replay_events
from rewind.replay.snapshot import SnapshotError, WorkspaceSnapshots
from rewind.sandbox.shell import DEFAULT_IMAGE, DockerShell, LocalShell, SandboxError
from rewind.sandbox.workspace import SandboxMode, Workspace, prepare_workspace
from rewind.tools import ToolRegistry
from rewind.tools.demo import DEMO_TOOLS
from rewind.tools.mcp import MCPConnectionError, MCPServerConfig, MCPToolset, load_mcp_config
from rewind.tools.workspace import workspace_tools

if TYPE_CHECKING:
    from collections.abc import Callable

    from rewind.models import ProviderResponse, RunResult, ToolCall, ToolResult
    from rewind.policy.policy import Decision
    from rewind.record.events import Event
    from rewind.sandbox.shell import ShellRunner

# command name -> (help text, milestone that implements it)
STUB_COMMANDS: dict[str, tuple[str, str]] = {
    "eval": ("Run an eval suite and report pass rates.", "M6"),
    "mcp": ("Serve recorded runs over MCP.", "M7"),
    "ui": ("Open the web trace viewer.", "M8"),
}

_PREVIEW_CHARS = 200
_EFFORTS: tuple[str, ...] = get_args(Effort)
_SANDBOXES: tuple[str, ...] = get_args(SandboxMode)

app = typer.Typer(
    name="rewind",
    help="Rewind: a flight recorder for AI agents.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console(soft_wrap=True)  # long paths and errors stay on one line
err_console = Console(stderr=True, soft_wrap=True)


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


class ConsoleApprover:
    """Asks for approval in the terminal: yes, no, or always (for this run)."""

    async def ask(self, call: ToolCall, decision: Decision) -> Approval:
        """Show the call and read the answer from stdin."""
        args = json.dumps(call.arguments, indent=2, ensure_ascii=False)
        console.print(
            Panel(args, title=f"{call.name} needs approval", subtitle=decision.reason),
            highlight=False,
        )
        while True:
            answer = await asyncio.to_thread(console.input, "Allow? [y]es / [n]o / [a]lways: ")
            match answer.strip().lower():
                case "y" | "yes":
                    return Approval.YES
                case "n" | "no" | "":
                    return Approval.NO
                case "a" | "always":
                    return Approval.ALWAYS
                case _:
                    console.print("Please answer y, n or a.")


def _make_approver() -> Approver | None:
    """Prompt in the terminal when interactive; otherwise calls needing approval are blocked."""
    return ConsoleApprover() if sys.stdin.isatty() else None


def _summary(result: RunResult) -> str:
    cost = f"${result.cost_usd:.4f}" if result.cost_usd is not None else "cost unknown"
    return (
        f"{result.stop_reason.value} · {result.steps} step{'s' if result.steps != 1 else ''} · "
        f"{result.usage.total_tokens:,} tokens · {cost}"
    )


def _choice(value: str | None, allowed: tuple[str, ...], option: str) -> str | None:
    if value is None or value in allowed:
        return value
    raise ValueError(f"{option} must be one of {', '.join(allowed)}, not {value!r}")


def _redactor(settings: Settings) -> Redactor:
    keys = [
        k.get_secret_value() for k in (settings.anthropic_api_key, settings.openai_api_key) if k
    ]
    return Redactor.from_environment(extra=keys)


async def _build_tools(
    stack: contextlib.AsyncExitStack,
    workspace: Workspace | None,
    sandbox: str,
    docker_image: str,
    policy: Policy,
    mcp_servers: dict[str, MCPServerConfig] | None = None,
    log_dir: Path | None = None,
) -> GuardedTools:
    """Demo tools without a workspace; workspace tools (local or Docker shell) with one.

    Tools from MCP servers are added either way.
    """
    if workspace is None:
        tools = list(DEMO_TOOLS)
    else:
        shell: ShellRunner
        if sandbox == "docker":
            shell = await stack.enter_async_context(DockerShell(workspace.root, image=docker_image))
        else:
            shell = LocalShell(workspace.root)
        tools = workspace_tools(workspace, shell)
    if mcp_servers:
        toolset = await stack.enter_async_context(MCPToolset(mcp_servers, log_dir=log_dir))
        console.print(
            f"[dim]MCP: {len(toolset.tools)} tools from {', '.join(mcp_servers)}[/dim]",
            highlight=False,
        )
        tools += toolset.tools
    return GuardedTools(ToolRegistry(tools), policy, _make_approver())


async def _run_in_workspace(
    task: str,
    config: RunConfig,
    settings: Settings,
    policy: Policy,
    workspace: Workspace | None,
    sandbox: str,
    docker_image: str,
    *,
    record: bool,
    repo_path: str | None,
    mcp_servers: dict[str, MCPServerConfig] | None = None,
) -> tuple[str | None, RunResult]:
    provider = create_provider(parse_model(config.model), settings)
    async with contextlib.AsyncExitStack() as stack:
        tools = await _build_tools(
            stack, workspace, sandbox, docker_image, policy, mcp_servers, settings.home / "logs"
        )
        if not record:
            result = await run_agent(
                task, config, provider, tools, pricing=settings.pricing, observer=_ConsoleObserver()
            )
            return None, result
        return await run_recorded(
            task,
            config,
            provider,
            tools,
            store=RunStore(settings.home),
            redactor=_redactor(settings),
            gate=tools,
            policy=policy,
            pricing=settings.pricing,
            observer=_ConsoleObserver(),
            repo=repo_path,
            sandbox=sandbox if workspace else None,
            workspace=str(workspace.root) if workspace else None,
            snapshot_root=workspace.root if workspace and workspace.is_copy else None,
        )


@app.command()
def run(
    ctx: typer.Context,
    task: Annotated[str, typer.Argument(help="What the agent should do.")],
    repo: Annotated[
        Path | None,
        typer.Option(help="Project to work on. Without it, only harmless demo tools are offered."),
    ] = None,
    sandbox: Annotated[
        str,
        typer.Option(help="workdir: work on a copy (default) | docker: copy + container | none."),
    ] = "workdir",
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="claude-*, anthropic:<id>, openai:<id> or ollama:<id>."),
    ] = None,
    policy_file: Annotated[
        Path | None, typer.Option("--policy", help="Policy YAML (default: built-in policy).")
    ] = None,
    max_steps: Annotated[int, typer.Option(min=1, help="Stop after this many steps.")] = 25,
    max_cost: Annotated[
        float | None, typer.Option(help="Stop once spend reaches this (USD).")
    ] = None,
    max_time: Annotated[float | None, typer.Option(help="Wall-clock limit in seconds.")] = None,
    effort: Annotated[
        str | None, typer.Option(help="low | medium | high | xhigh | max (Claude only).")
    ] = "high",
    system: Annotated[str | None, typer.Option(help="Override the system prompt.")] = None,
    docker_image: Annotated[str, typer.Option(help="Image for --sandbox docker.")] = DEFAULT_IMAGE,
    record: Annotated[
        bool, typer.Option("--record/--no-record", help="Save the run for show/replay.")
    ] = True,
    mcp_config: Annotated[
        Path | None, typer.Option(help="JSON file with mcpServers to add their tools.")
    ] = None,
    context_window: Annotated[
        int | None,
        typer.Option(min=1, help="Context window in tokens (compaction starts at 70%)."),
    ] = None,
    compaction: Annotated[
        bool, typer.Option("--compaction/--no-compaction", help="Summarize old turns when full.")
    ] = True,
) -> None:
    """Run an agent on a task. With --repo it can read, edit and test that project."""
    settings: Settings = ctx.obj
    try:
        sandbox_mode = cast("SandboxMode", _choice(sandbox, _SANDBOXES, "--sandbox"))
        effort_level = cast(
            "Effort | None", None if effort == "none" else _choice(effort, _EFFORTS, "--effort")
        )
        policy = Policy.load(policy_file) if policy_file else Policy.builtin()
        config = RunConfig(
            model=model or settings.default_model,
            max_steps=max_steps,
            max_cost_usd=max_cost,
            max_wall_seconds=max_time,
            system=system if system is not None else (load_prompt("coding_v1") if repo else None),
            effort=effort_level,
            context_window=context_window,
            compaction=compaction,
        )
        check_config(config, settings.pricing)
        mcp_servers = load_mcp_config(mcp_config) if mcp_config else None
        workspace = (
            prepare_workspace(repo, sandbox_mode, settings.home / "sandboxes") if repo else None
        )
    except (UnknownModelError, ConfigError, ValueError, NotADirectoryError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc

    if workspace is not None:
        where = "a copy of your repo" if workspace.is_copy else "your repo IN PLACE"
        console.print(f"[dim]Working in {where}: {workspace.root}[/dim]", highlight=False)
        if system is None and (notes := load_project_notes(workspace.root)):
            console.print(f"[dim]Using project notes from {notes[0]}[/dim]", highlight=False)
            config = config.model_copy(
                update={"system": with_project_notes(config.system, workspace.root)}
            )

    try:
        run_id, result = asyncio.run(
            _run_in_workspace(
                task,
                config,
                settings,
                policy,
                workspace,
                sandbox_mode,
                docker_image,
                record=record,
                repo_path=str(repo.resolve()) if repo else None,
                mcp_servers=mcp_servers,
            )
        )
    except (SandboxError, MCPConnectionError, RewindError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc

    if result.final_text:
        console.print(result.final_text, markup=False, highlight=False)
    if result.error:
        err_console.print(f"[red]Stopped:[/red] {result.error}", highlight=False)
    console.print(f"[dim]{_summary(result)}[/dim]")
    if workspace is not None and workspace.is_copy:
        console.print(
            f"[dim]Changes are in {workspace.root}; your original repo was not modified.[/dim]",
            highlight=False,
        )
    if run_id:
        console.print(f"[dim]Recorded as {run_id} · rewind show {run_id}[/dim]", highlight=False)
    if result.stop_reason is not StopReason.COMPLETED:
        raise typer.Exit(code=1)


@app.command()
def runs(
    ctx: typer.Context,
    status: Annotated[str | None, typer.Option(help="Only runs with this status.")] = None,
    model: Annotated[str | None, typer.Option(help="Only models containing this text.")] = None,
    limit: Annotated[int, typer.Option(min=1, help="How many runs to show.")] = 20,
) -> None:
    """List recorded runs, newest first."""
    found = RunStore(ctx.obj.home).list_runs(status=status, model=model, limit=limit)
    if not found:
        console.print('No runs recorded yet. Try `rewind run "..."`.')
        return
    console.print(runs_table(found))


@app.command()
def show(
    ctx: typer.Context,
    run_ref: Annotated[
        str, typer.Argument(metavar="RUN", help="Run id, unique prefix, or 'last'.")
    ],
    step: Annotated[int | None, typer.Option(min=1, help="Show one step in full.")] = None,
    files: Annotated[
        bool, typer.Option("--files", help="With --step: show the file changes of that step.")
    ] = False,
) -> None:
    """Show a recorded run step by step."""
    store = RunStore(ctx.obj.home)
    try:
        summary = store.get_run(run_ref)
        events = store.read_events(summary.id)
    except RunNotFoundError as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc
    render_run(console, summary, events, step=step)
    if files:
        if step is None:
            err_console.print("[red]Error:[/red] --files needs --step N")
            raise typer.Exit(code=2)
        _show_step_files(store, Cassette.from_events(events), step)


def _show_step_files(store: RunStore, cassette: Cassette, step: int) -> None:
    workspace = cassette.start.get("workspace")
    steps = cassette.steps
    if not workspace or not cassette.start.get("snapshots") or not 1 <= step <= len(steps):
        console.print("[yellow]No file snapshots for this step.[/yellow]")
        return
    before = steps[step - 1].snapshot
    after = steps[step].snapshot if step < len(steps) else cassette.final_snapshot
    if not before or not after:
        console.print("[yellow]No file snapshots for this step.[/yellow]")
        return
    snaps = WorkspaceSnapshots(Path(workspace), store.snapshot_dir(cassette.run_id))
    try:
        patch = asyncio.run(snaps.diff(before, after))
    except SnapshotError as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc
    console.rule(f"[bold]Files changed in step {step}[/bold]", align="left", style="dim")
    console.print(patch or "[dim](no file changes)[/dim]", markup=not patch, highlight=False)


def _load_events(store: RunStore, ref: str) -> list[Event]:
    try:
        return store.read_events(ref)
    except RunNotFoundError as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc


@app.command()
def replay(
    ctx: typer.Context,
    run_ref: Annotated[
        str, typer.Argument(metavar="RUN", help="Run id, unique prefix, or 'last'.")
    ],
    strict: Annotated[
        bool,
        typer.Option("--strict/--lenient", help="Fail on any request drift, or only warn."),
    ] = True,
) -> None:
    """Replay a recorded run through the current code, with zero model calls."""
    events = _load_events(RunStore(ctx.obj.home), run_ref)
    report = asyncio.run(replay_events(events, strict=strict))
    if report.identical:
        console.print(f"[green]✓[/green] {report.run_id}: {report.summary}", highlight=False)
        for warning in report.warnings:
            console.print(f"[yellow]drift[/yellow] {warning}", highlight=False)
        return
    console.print(f"[red]✗[/red] {report.run_id}: {report.summary}", highlight=False)
    if report.mismatch:
        console.print(report.mismatch, markup=False, highlight=False)
    raise typer.Exit(code=1)


@app.command()
def fork(
    ctx: typer.Context,
    run_ref: Annotated[
        str, typer.Argument(metavar="RUN", help="Run id, unique prefix, or 'last'.")
    ],
    at: Annotated[int, typer.Option("--at", min=1, help="First step to run live.")],
    model: Annotated[
        str | None, typer.Option("--model", "-m", help="Model for the live part.")
    ] = None,
    prompt: Annotated[
        Path | None, typer.Option(help="File with a new system prompt for the live part.")
    ] = None,
    policy_file: Annotated[Path | None, typer.Option("--policy", help="Policy YAML.")] = None,
    max_steps: Annotated[int | None, typer.Option(min=1, help="New step limit.")] = None,
    docker_image: Annotated[str, typer.Option(help="Image for docker sandboxes.")] = DEFAULT_IMAGE,
    mcp_config: Annotated[
        Path | None, typer.Option(help="JSON file with mcpServers for the live part.")
    ] = None,
) -> None:
    """Re-run a recorded run from step N with changes; earlier steps are replayed."""
    settings: Settings = ctx.obj
    store = RunStore(settings.home)
    try:
        run_id = store.resolve_id(run_ref)
        cassette = resolve_source(store, run_id, at)
        overrides = ForkOverrides(
            model=model,
            system=prompt.read_text(encoding="utf-8") if prompt else None,
            policy=Policy.load(policy_file) if policy_file else None,
            max_steps=max_steps,
        )
        plan = plan_fork(cassette, at, overrides)
        check_config(plan.config, settings.pricing)
        mcp_servers = load_mcp_config(mcp_config) if mcp_config else None
    except (
        RunNotFoundError,
        ForkError,
        ConfigError,
        UnknownModelError,
        ValueError,
        OSError,
    ) as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc
    if cassette.run_id != run_id:
        console.print(
            f"[dim]Step {at} comes from {cassette.run_id} ({run_id} only replayed it); "
            "forking that run.[/dim]",
            highlight=False,
        )
    try:
        fork_id, result = asyncio.run(_fork(plan, settings, store, docker_image, mcp_servers))
    except (ForkError, SandboxError, SnapshotError, MCPConnectionError, RewindError) as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc
    if result.final_text:
        console.print(result.final_text, markup=False, highlight=False)
    if result.error:
        err_console.print(f"[red]Stopped:[/red] {result.error}", highlight=False)
    console.print(f"[dim]{_summary(result)}[/dim]")
    console.print(
        f"[dim]Recorded as {fork_id} (fork of {plan.cassette.run_id} at step {at}) · "
        f"rewind diff {plan.cassette.run_id} {fork_id}[/dim]",
        highlight=False,
    )
    if result.stop_reason is not StopReason.COMPLETED:
        raise typer.Exit(code=1)


async def _fork(
    plan: ForkPlan,
    settings: Settings,
    store: RunStore,
    docker_image: str,
    mcp_servers: dict[str, MCPServerConfig] | None = None,
) -> tuple[str, RunResult]:
    workspace = await restore_workspace(store, plan, settings.home / "sandboxes")
    if workspace is not None:
        console.print(
            f"[dim]Files restored to step {plan.at} in {workspace.root}[/dim]", highlight=False
        )
    sandbox = str(plan.cassette.start.get("sandbox") or "workdir")
    policy = plan.policy or Policy.builtin()
    async with contextlib.AsyncExitStack() as stack:
        tools = await _build_tools(
            stack, workspace, sandbox, docker_image, policy, mcp_servers, settings.home / "logs"
        )
        return await run_fork(
            plan,
            store=store,
            provider=create_provider(parse_model(plan.config.model), settings),
            tools=tools,
            redactor=_redactor(settings),
            workspace=workspace,
            pricing=settings.pricing,
            observer=_ConsoleObserver(),
        )


@app.command()
def diff(
    ctx: typer.Context,
    run_a: Annotated[str, typer.Argument(metavar="A", help="First run.")],
    run_b: Annotated[str, typer.Argument(metavar="B", help="Second run.")],
) -> None:
    """Compare two runs step by step and show where they first differ."""
    store = RunStore(ctx.obj.home)
    render_diff(console, diff_runs(_load_events(store, run_a), _load_events(store, run_b)))


@app.command()
def export(
    ctx: typer.Context,
    run_ref: Annotated[
        str, typer.Argument(metavar="RUN", help="Run id, unique prefix, or 'last'.")
    ],
    fmt: Annotated[str, typer.Option("--format", help="jsonl (otlp arrives in M7).")] = "jsonl",
    output: Annotated[Path | None, typer.Option("--output", "-o", help="File to write.")] = None,
) -> None:
    """Export a run's event log."""
    if fmt != "jsonl":
        err_console.print(f"[red]Error:[/red] format {fmt!r} is not supported yet (only jsonl).")
        raise typer.Exit(code=2)
    store = RunStore(ctx.obj.home)
    try:
        path = store.events_path(store.resolve_id(run_ref))
    except RunNotFoundError as exc:
        err_console.print(f"[red]Error:[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc
    text = path.read_text(encoding="utf-8")
    if output is None:
        sys.stdout.write(text)
    else:
        output.write_text(text, encoding="utf-8")
        console.print(f"Wrote {len(text.splitlines())} events to {output}", highlight=False)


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
