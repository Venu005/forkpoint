"""Command-line entry point. Commands not built yet are stubs naming their milestone."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import threading
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast, get_args

import typer
import uvicorn
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.text import Text

from forkpoint import __version__
from forkpoint.config import Settings, load_settings
from forkpoint.context.memory import load_project_notes, with_project_notes
from forkpoint.errors import ConfigError, ForkpointError, UnknownModelError
from forkpoint.evals.baseline import Baseline, compare, make_baseline
from forkpoint.evals.report import to_markdown
from forkpoint.evals.runner import EvalOptions, JudgeUnavailableError, run_suite
from forkpoint.evals.task import load_suite
from forkpoint.loop import LoopObserver, RunConfig, check_config, run_agent
from forkpoint.mcp_server.server import build_server
from forkpoint.models import Effort, StopReason
from forkpoint.otel.exporter import DEFAULT_ENDPOINT, ExportError, export_run
from forkpoint.policy import Approval, Approver, GuardedTools, Policy
from forkpoint.prompts import load_prompt
from forkpoint.providers import create_provider, parse_model
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor, local_path
from forkpoint.record.store import RunNotFoundError, RunStore
from forkpoint.record.view import render_diff, render_run, runs_table
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.diff import diff_runs
from forkpoint.replay.fork import (
    ForkError,
    ForkOverrides,
    ForkPlan,
    plan_fork,
    resolve_source,
    restore_workspace,
    run_fork,
)
from forkpoint.replay.replayer import replay_events
from forkpoint.replay.snapshot import SnapshotError, WorkspaceSnapshots
from forkpoint.sandbox.shell import DEFAULT_IMAGE, DockerShell, LocalShell, SandboxError
from forkpoint.sandbox.workspace import SandboxMode, Workspace, prepare_workspace
from forkpoint.tools import ToolRegistry
from forkpoint.tools.demo import DEMO_TOOLS
from forkpoint.tools.mcp import MCPConnectionError, MCPServerConfig, MCPToolset, load_mcp_config
from forkpoint.tools.workspace import workspace_tools
from forkpoint.ui.api import STATIC_DIR, create_app

if TYPE_CHECKING:
    from forkpoint.evals.report import TrialResult
    from forkpoint.models import ProviderResponse, RunResult, ToolCall, ToolResult
    from forkpoint.policy.policy import Decision
    from forkpoint.record.events import Event
    from forkpoint.sandbox.shell import ShellRunner

_PREVIEW_CHARS = 200
_EFFORTS: tuple[str, ...] = get_args(Effort)
_SANDBOXES: tuple[str, ...] = get_args(SandboxMode)

app = typer.Typer(
    name="forkpoint",
    help="Forkpoint: a flight recorder for AI agents.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console(soft_wrap=True)  # long paths and errors stay on one line
err_console = Console(stderr=True, soft_wrap=True)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"forkpoint {__version__}")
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
        err_console.print(f"[red]Config error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW_CHARS else flat[:_PREVIEW_CHARS] + "…"


class _ConsoleObserver(LoopObserver):
    """Prints tool activity as the run goes."""

    def on_response(self, step: int, response: ProviderResponse) -> None:
        if response.message.tool_calls and response.message.text:
            console.print(f"[dim]step {step}:[/dim] {escape(_preview(response.message.text))}")

    def on_tool_result(self, step: int, call: ToolCall, result: ToolResult) -> None:
        args = json.dumps(call.arguments, ensure_ascii=False)
        console.print(
            f"[cyan]→ {escape(call.name)}[/cyan]({escape(_preview(args))})", highlight=False
        )
        style = "red" if result.is_error else "green"
        console.print(f"[{style}]← {escape(_preview(result.content))}[/{style}]", highlight=False)


class ConsoleApprover:
    """Asks for approval in the terminal: yes, no, or always (for this run)."""

    async def ask(self, call: ToolCall, decision: Decision) -> Approval:
        """Show the call and read the answer from stdin."""
        args = json.dumps(call.arguments, indent=2, ensure_ascii=False)
        console.print(
            Panel(
                Text(args),
                title=f"{escape(call.name)} needs approval",
                subtitle=escape(decision.reason),
            ),
            highlight=False,
        )
        while True:
            answer = await asyncio.to_thread(console.input, r"Allow? \[y]es / \[n]o / \[a]lways: ")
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


def _auto_export(settings: Settings, store: RunStore, run_ids: list[str]) -> None:
    """Send runs to the configured OpenTelemetry endpoint; problems only warn."""
    if not settings.otel_endpoint:
        return
    for run_id in run_ids:
        try:
            export_run(
                store.read_events(run_id),
                endpoint=settings.otel_endpoint,
                headers=settings.otel_headers,
            )
        except (ExportError, ValueError) as exc:
            err_console.print(
                f"[yellow]Trace export failed for {run_id}:[/yellow] {escape(str(exc))}"
            )
            return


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
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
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
    except (SandboxError, MCPConnectionError, ForkpointError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc

    if result.final_text:
        console.print(result.final_text, markup=False, highlight=False)
    if result.error:
        err_console.print(f"[red]Stopped:[/red] {escape(result.error)}", highlight=False)
    console.print(f"[dim]{_summary(result)}[/dim]")
    if workspace is not None and workspace.is_copy:
        console.print(
            f"[dim]Changes are in {workspace.root}; your original repo was not modified.[/dim]",
            highlight=False,
        )
    if run_id:
        console.print(f"[dim]Recorded as {run_id} · forkpoint show {run_id}[/dim]", highlight=False)
        _auto_export(settings, RunStore(settings.home), [run_id])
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
        console.print('No runs recorded yet. Try `forkpoint run "..."`.')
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
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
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
    snaps = WorkspaceSnapshots(local_path(str(workspace)), store.snapshot_dir(cassette.run_id))
    try:
        patch = asyncio.run(snaps.diff(before, after))
    except SnapshotError as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc
    console.rule(f"[bold]Files changed in step {step}[/bold]", align="left", style="dim")
    console.print(patch or "[dim](no file changes)[/dim]", markup=not patch, highlight=False)


def _load_events(store: RunStore, ref: str) -> list[Event]:
    try:
        return store.read_events(ref)
    except RunNotFoundError as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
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
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc
    if cassette.run_id != run_id:
        console.print(
            f"[dim]Step {at} comes from {cassette.run_id} ({run_id} only replayed it); "
            "forking that run.[/dim]",
            highlight=False,
        )
    try:
        fork_id, result = asyncio.run(_fork(plan, settings, store, docker_image, mcp_servers))
    except (ForkError, SandboxError, SnapshotError, MCPConnectionError, ForkpointError) as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc
    if result.final_text:
        console.print(result.final_text, markup=False, highlight=False)
    if result.error:
        err_console.print(f"[red]Stopped:[/red] {escape(result.error)}", highlight=False)
    console.print(f"[dim]{_summary(result)}[/dim]")
    _auto_export(settings, store, [fork_id])
    console.print(
        f"[dim]Recorded as {fork_id} (fork of {plan.cassette.run_id} at step {at}) · "
        f"forkpoint diff {plan.cassette.run_id} {fork_id}[/dim]",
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


@app.command(name="eval")
def eval_command(
    ctx: typer.Context,
    bench: Annotated[Path, typer.Argument(help="A task folder, or a folder of task folders.")],
    models: Annotated[
        str | None, typer.Option(help="Comma-separated models (default: your default model).")
    ] = None,
    trials: Annotated[int, typer.Option(min=1, help="Runs per task per model.")] = 1,
    concurrency: Annotated[int, typer.Option(min=1, help="Trials running at once.")] = 4,
    task: Annotated[str | None, typer.Option(help="Only task ids matching this glob.")] = None,
    tag: Annotated[
        list[str] | None, typer.Option(help="Only tasks with this tag (repeatable).")
    ] = None,
    sandbox: Annotated[str, typer.Option(help="workdir (default) or docker.")] = "workdir",
    judge_model: Annotated[
        str | None,
        typer.Option(help="Model for llm_judge checks (default: judge_model in config.toml)."),
    ] = None,
    output: Annotated[
        Path | None, typer.Option(help="Folder for report.md and report.json.")
    ] = None,
    summary_file: Annotated[
        Path | None, typer.Option(help="Write the Markdown summary here (e.g. for PR comments).")
    ] = None,
    save_baseline: Annotated[Path | None, typer.Option(help="Save results as a baseline.")] = None,
    compare_to: Annotated[
        Path | None, typer.Option("--compare", help="Baseline to compare against.")
    ] = None,
    fail_under: Annotated[
        float, typer.Option(min=0, help="Fail if a model drops more than this many points.")
    ] = 5.0,
    record: Annotated[
        bool, typer.Option("--record/--no-record", help="Record every trial as a run.")
    ] = True,
) -> None:
    """Run an eval suite and report pass rates; exit 1 on a baseline regression."""
    settings: Settings = ctx.obj
    model_list = [m.strip() for m in (models or settings.default_model).split(",") if m.strip()]
    judge_model = judge_model or settings.judge_model
    try:
        tasks = load_suite(bench, task_glob=task, tags=set(tag) if tag else None)
        _choice(sandbox, ("workdir", "docker"), "--sandbox")
        for model in [*model_list, judge_model]:
            parse_model(model)
        baseline = Baseline.load(compare_to) if compare_to else None
    except (ConfigError, UnknownModelError, ValueError) as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc

    console.print(
        f"[bold]Evaluating {len(tasks)} task(s) x {trials} trial(s) "
        f"on {', '.join(model_list)}[/bold]"
    )

    def progress(result: TrialResult) -> None:
        mark = "[green]✓[/green]" if result.passed else "[red]✗[/red]"
        cost = f"${result.cost_usd:.4f}" if result.cost_usd is not None else "cost n/a"
        why = "" if result.passed else f" [dim]({result.failure})[/dim]"
        console.print(
            f"{mark} {result.task_id} · {result.model} · trial {result.trial} · "
            f"{result.steps} steps · {cost}{why}",
            highlight=False,
        )

    store = RunStore(settings.home) if record else None
    try:
        report = asyncio.run(
            run_suite(
                tasks,
                EvalOptions(
                    models=model_list,
                    trials=trials,
                    concurrency=concurrency,
                    sandbox=sandbox,
                    judge_model=judge_model,
                ),
                provider_factory=lambda model: create_provider(parse_model(model), settings),
                sandboxes=settings.home / "sandboxes",
                store=store,
                redactor=_redactor(settings) if record else None,
                pricing=settings.pricing,
                suite_name=bench.resolve().name,
                on_trial=progress,
            )
        )
    except JudgeUnavailableError as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc
    if store is not None:
        _auto_export(settings, store, [r.run_id for r in report.results if r.run_id])
    comparison = compare(report, baseline, fail_under) if baseline else None
    markdown = to_markdown(report, extra=comparison.to_markdown() if comparison else "")
    console.print(Markdown(markdown))
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        (output / "report.md").write_text(markdown, encoding="utf-8")
        (output / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[dim]Report written to {output}[/dim]", highlight=False)
    if summary_file is not None:
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        summary_file.write_text(markdown, encoding="utf-8")
    reports_dir = settings.home / "evals"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_name = f"{report.created_at:%Y%m%d-%H%M%S}-{report.suite}.json"
    (reports_dir / report_name).write_text(report.model_dump_json(), encoding="utf-8")
    if save_baseline is not None:
        make_baseline(report).save(save_baseline)
        console.print(f"[dim]Baseline saved to {save_baseline}[/dim]", highlight=False)
    if comparison is not None and comparison.regressed:
        err_console.print("[red]Agent quality regressed against the baseline.[/red]")
        raise typer.Exit(code=1)


@app.command()
def mcp(
    ctx: typer.Context,
    http: Annotated[
        int | None, typer.Option(min=1, max=65535, help="Serve streamable HTTP on this port.")
    ] = None,
    host: Annotated[str, typer.Option(help="Interface for --http.")] = "127.0.0.1",
    allow_run: Annotated[
        bool, typer.Option(help="Also offer run_eval, which calls models and costs money.")
    ] = False,
) -> None:
    """Serve recorded runs over MCP (stdio by default) for Claude Code, Cursor, etc."""
    settings: Settings = ctx.obj

    async def eval_runner(
        bench: str, models: str | None, task: str | None, tag: str | None, trials: int
    ) -> str:
        model_list = [m.strip() for m in (models or settings.default_model).split(",") if m]
        tasks = await asyncio.to_thread(
            load_suite, Path(bench), task_glob=task, tags={tag} if tag else None
        )
        report = await run_suite(
            tasks,
            EvalOptions(models=model_list, trials=trials),
            provider_factory=lambda model: create_provider(parse_model(model), settings),
            sandboxes=settings.home / "sandboxes",
            store=RunStore(settings.home),
            redactor=_redactor(settings),
            pricing=settings.pricing,
            suite_name=Path(bench).name or "bench",
        )
        return to_markdown(report)

    server = build_server(RunStore(settings.home), allow_run=allow_run, eval_runner=eval_runner)
    if http is None:
        # stdout carries the protocol in stdio mode: status goes to stderr only.
        err_console.print("[dim]Forkpoint MCP server on stdio[/dim]")
        asyncio.run(server.run_stdio_async())
    else:
        err_console.print(f"[dim]Forkpoint MCP server on http://{host}:{http}/mcp[/dim]")
        asyncio.run(server.run_streamable_http_async(host=host, port=http))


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
    fmt: Annotated[
        str, typer.Option("--format", help="jsonl (the event log) or otlp (OpenTelemetry).")
    ] = "jsonl",
    output: Annotated[Path | None, typer.Option("--output", "-o", help="File to write.")] = None,
    endpoint: Annotated[
        str | None, typer.Option(help="OTLP/HTTP endpoint for --format otlp.")
    ] = None,
) -> None:
    """Export a run as its JSONL event log, or as an OpenTelemetry trace."""
    settings: Settings = ctx.obj
    if fmt not in {"jsonl", "otlp"}:
        err_console.print(f"[red]Error:[/red] --format must be jsonl or otlp, not {fmt!r}")
        raise typer.Exit(code=2)
    store = RunStore(settings.home)
    try:
        path = store.events_path(store.resolve_id(run_ref))
    except RunNotFoundError as exc:
        err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
        raise typer.Exit(code=2) from exc
    if fmt == "otlp":
        target = endpoint or settings.otel_endpoint or DEFAULT_ENDPOINT
        try:
            spans = export_run(
                store.read_events(path.stem), endpoint=target, headers=settings.otel_headers
            )
        except ExportError as exc:
            err_console.print(f"[red]Error:[/red] {escape(str(exc))}", highlight=False)
            raise typer.Exit(code=1) from exc
        console.print(f"Sent {spans} spans for {path.stem} to {target}", highlight=False)
        return
    text = path.read_text(encoding="utf-8")
    if output is None:
        sys.stdout.write(text)
    else:
        output.write_text(text, encoding="utf-8")
        console.print(f"Wrote {len(text.splitlines())} events to {output}", highlight=False)


_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


@app.command()
def ui(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(min=1, max=65535, help="Port to listen on.")] = 7777,
    host: Annotated[
        str, typer.Option(help="Interface to bind (no auth: keep it local).")
    ] = "127.0.0.1",
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the viewer in your browser.")
    ] = True,
) -> None:
    """Open the web viewer: runs, step timelines, diffs, replay and eval reports."""
    settings: Settings = ctx.obj
    if host not in _LOOPBACK:
        err_console.print(
            f"[yellow]Warning:[/yellow] the viewer has no authentication; {host} may expose "
            "your runs to the network."
        )
    if not (STATIC_DIR / "index.html").is_file():
        err_console.print(
            "[yellow]The web app isn't built in this checkout; only the API is served.[/yellow] "
            "Build it with: npm --prefix ui/web ci && npm --prefix ui/web run build"
        )
    viewer = create_app(RunStore(settings.home), evals_dir=settings.home / "evals")
    url = f"http://{host}:{port}/"
    console.print(f"Forkpoint viewer on {url} (Ctrl-C to stop)", highlight=False)
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(viewer, host=host, port=port, log_level="warning")


def main() -> None:
    """Console-script entry point."""
    app()
