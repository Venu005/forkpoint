"""Rendering recorded runs for the terminal."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import TYPE_CHECKING, Any

from rich.markup import escape
from rich.table import Table

from forkpoint.record.events import Event, EventType

if TYPE_CHECKING:
    from rich.console import Console

    from forkpoint.record.store import RunSummary
    from forkpoint.replay.diff import RunDiff

_PREVIEW = 300
_STATUS_STYLE = {
    "completed": "green",
    "running": "yellow",
    "crashed": "red",
    "error": "red",
}


def _preview(text: str, full: bool) -> str:
    if full:
        return text
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW else flat[:_PREVIEW] + "…"


def _status(status: str) -> str:
    return f"[{_STATUS_STYLE.get(status, 'magenta')}]{status}[/]"


def _cost(cost: float | None) -> str:
    return f"${cost:.4f}" if cost is not None else "-"


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    return f"{seconds:.1f}s" if seconds < 60 else f"{seconds / 60:.1f}m"


def runs_table(runs: list[RunSummary]) -> Table:
    """A table of runs for ``forkpoint runs``."""
    table = Table(box=None, header_style="bold", pad_edge=False)
    # The id and status must stay readable (ids are copied into other commands);
    # task and model shrink first on narrow terminals.
    table.add_column("ID", no_wrap=True, min_width=22)
    table.add_column("Started", no_wrap=True, overflow="ellipsis")
    table.add_column("Task", ratio=1, overflow="ellipsis", no_wrap=True)
    table.add_column("Model", overflow="ellipsis", no_wrap=True, max_width=24)
    table.add_column("Status", no_wrap=True, min_width=9)
    for column in ("Steps", "Tokens", "Cost", "Time"):
        table.add_column(column, justify="right", no_wrap=True)
    for run in runs:
        table.add_row(
            run.id,
            run.created_at.astimezone().strftime("%m-%d %H:%M"),
            escape(_preview(run.task, full=False)[:48]),
            escape(run.model),
            _status(run.status),
            str(run.steps),
            f"{run.total_tokens:,}",
            _cost(run.cost_usd),
            _duration(run.duration_s),
        )
    return table


def _args(arguments: dict[str, Any]) -> str:
    return json.dumps(arguments, ensure_ascii=False)


def render_run(
    console: Console, run: RunSummary, events: list[Event], step: int | None = None
) -> None:
    """Print a run step by step. With ``step``, print only that step, untruncated."""
    full = step is not None
    console.print(f"[bold]Run {run.id}[/bold]  {_status(run.status)}")
    console.print(f"[dim]task:[/dim] {escape(run.task)}")
    console.print(
        f"[dim]model:[/dim] {escape(run.model)}  [dim]steps:[/dim] {run.steps}  "
        f"[dim]tokens:[/dim] {run.total_tokens:,}  [dim]cost:[/dim] {_cost(run.cost_usd)}  "
        f"[dim]time:[/dim] {_duration(run.duration_s)}"
    )
    if run.workspace:
        console.print(f"[dim]workspace:[/dim] {escape(run.workspace)} ({run.sandbox})")

    by_step: dict[int, list[Event]] = defaultdict(list)
    for event in events:
        by_step[event.step].append(event)
    steps = [step] if step is not None else sorted(s for s in by_step if s > 0)
    if step is not None and step not in by_step:
        console.print(f"[red]Run {run.id} has no step {step}.[/red]")
        return

    for number in steps:
        _render_step(console, number, by_step[number], full)

    end = next((e for e in reversed(events) if e.type is EventType.RUN_END), None)
    if end is not None and step is None:
        console.rule(style="dim")
        stop = end.payload.get("stop_reason", "?")
        console.print(f"[bold]Finished:[/bold] {_status(str(stop))}")
        if end.payload.get("error"):
            console.print(f"[red]{escape(str(end.payload['error']))}[/red]")
        if end.payload.get("final_text"):
            console.print(escape(str(end.payload["final_text"])))
    elif end is None and step is None:
        console.print(
            "[yellow]No run.end event: the run is still going or was interrupted.[/yellow]"
        )


def _render_step(console: Console, number: int, events: list[Event], full: bool) -> None:
    console.rule(f"[bold]Step {number}[/bold]", align="left", style="dim")
    decisions = {
        e.payload["tool_call_id"]: e.payload for e in events if e.type is EventType.POLICY_DECISION
    }
    results = {
        e.payload["result"]["tool_call_id"]: e.payload
        for e in events
        if e.type is EventType.TOOL_RESULT
    }
    for event in events:
        payload = event.payload
        if event.type is EventType.LLM_REQUEST and full and "purpose" not in payload:
            console.print(
                f"[dim]request: {payload['message_count']} messages, "
                f"hash {payload['request_hash'][:12]}[/dim]"
            )
        elif event.type is EventType.CONTEXT_COMPACTION:
            console.print(
                f"[magenta]context compacted before step {payload['before_step']}: "
                f"{payload['removed_messages']} messages summarized, "
                f"~{payload['before_tokens']:,} → ~{payload['after_tokens']:,} tokens[/magenta]"
            )
            if full:
                console.print(f"[dim]{escape(str(payload['summary']))}[/dim]")
        elif payload.get("purpose") == "compaction":
            continue  # the summary call is shown through its context.compaction event
        elif event.type is EventType.LLM_RESPONSE:
            response = payload["response"]
            texts = [
                block["text"]
                for block in response["message"]["content"]
                if block.get("type") == "text"
            ]
            usage = response["usage"]
            console.print(
                f"[dim]model replied in {payload['duration_ms']} ms · "
                f"{usage['input_tokens']:,} in / {usage['output_tokens']:,} out · "
                f"{response['finish_reason']}[/dim]"
            )
            for text in texts:
                console.print(escape(_preview(text, full)))
        elif event.type is EventType.TOOL_CALL:
            call = payload["call"]
            arguments = escape(_preview(_args(call["arguments"]), full))
            console.print(f"[cyan]→ {escape(call['name'])}[/cyan]({arguments})")
            decision = decisions.get(call["id"])
            if decision and not (decision["action"] == "allow" and decision["outcome"] == "ran"):
                note = decision["outcome"]
                if decision.get("approval"):
                    note += f", approval: {decision['approval']}"
                style = "yellow" if decision["outcome"] == "ran" else "red"
                console.print(
                    f"  [{style}]policy {decision['action']} → {note}[/{style}] "
                    f"[dim]({escape(decision['reason'])})[/dim]"
                )
            outcome = results.get(call["id"])
            if outcome:
                result = outcome["result"]
                style = "red" if result["is_error"] else "green"
                console.print(
                    f"  [{style}]← {escape(_preview(result['content'], full))}[/{style}] "
                    f"[dim]{outcome['duration_ms']} ms[/dim]"
                )
        elif event.type is EventType.ERROR:
            console.print(f"[red]error: {escape(str(payload.get('message')))}[/red]")


def render_diff(console: Console, diff: RunDiff) -> None:
    """Print two runs side by side, highlighting where they diverge."""
    console.print(f"[bold]A[/bold] {diff.a_id}   [bold]B[/bold] {diff.b_id}")
    if diff.related:
        console.print(f"[dim]{escape(diff.related)}[/dim]")
    first = diff.first_divergence
    table = Table(box=None, header_style="bold", pad_edge=False, expand=True)
    table.add_column("Step", justify="right", no_wrap=True)
    table.add_column("A", ratio=1, overflow="fold")
    table.add_column("B", ratio=1, overflow="fold")
    for row in diff.steps:
        a = escape(row.a.describe()) if row.a else "[dim]—[/dim]"
        b = escape(row.b.describe()) if row.b else "[dim]—[/dim]"
        if row.same:
            table.add_row(str(row.step), f"[dim]{a}[/dim]", "[dim]same[/dim]")
        else:
            marker = " ◀ first difference" if row.step == first else ""
            table.add_row(
                f"[bold yellow]{row.step}[/bold yellow]", a, b + f"[yellow]{marker}[/yellow]"
            )
    console.print(table)

    outcome = Table(box=None, header_style="bold", pad_edge=False)
    for column in ("", "A", "B", "Δ"):
        outcome.add_column(column, justify="right" if column else "left")
    outcome.add_row("result", _status(str(diff.a.stop)), _status(str(diff.b.stop)), "")
    outcome.add_row(
        "steps", str(diff.a.steps), str(diff.b.steps), f"{diff.b.steps - diff.a.steps:+d}"
    )
    outcome.add_row(
        "tokens", f"{diff.a.tokens:,}", f"{diff.b.tokens:,}", f"{diff.b.tokens - diff.a.tokens:+,}"
    )
    cost_delta = (
        f"{diff.b.cost_usd - diff.a.cost_usd:+.4f}"
        if diff.a.cost_usd is not None and diff.b.cost_usd is not None
        else ""
    )
    outcome.add_row("cost", _cost(diff.a.cost_usd), _cost(diff.b.cost_usd), cost_delta)
    outcome.add_row("time", _duration(diff.a.duration_s), _duration(diff.b.duration_s), "")
    console.print(outcome)
    if first is None:
        console.print("[green]The runs made the same choices at every step.[/green]")
    else:
        console.print(f"[yellow]The runs first differ at step {first}.[/yellow]")
