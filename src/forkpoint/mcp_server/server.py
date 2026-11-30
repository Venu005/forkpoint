"""An MCP server over recorded runs.

Any MCP client (Claude Code, Claude Desktop, Cursor...) can list runs, read them step by
step, diff them, search their events and replay them. Everything is read-only and free:
replay makes no model calls. ``run_eval`` (which spends money on model calls) is only
registered when the server is started with ``allow_run``.
"""

from __future__ import annotations

import io
import json
from typing import TYPE_CHECKING

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from rich.console import Console

from forkpoint import __version__
from forkpoint.record.events import Event
from forkpoint.record.store import RunNotFoundError
from forkpoint.record.view import render_diff, render_run, runs_table
from forkpoint.replay.diff import diff_runs
from forkpoint.replay.replayer import replay_events

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from forkpoint.record.store import RunStore

MAX_SEARCH_RESULTS = 100
_SNIPPET = 160

INSTRUCTIONS = (
    "Forkpoint records AI agent runs. Use list_runs to find runs (newest first), get_run for a "
    "step-by-step view, get_step for one step in full, diff_runs to see where two runs went "
    "different ways, search_events to find runs mentioning something, and replay_run to check "
    "whether a run still behaves the same with the current code (no model calls). Run ids can "
    "be a full id, a unique prefix, the 6-character suffix, or 'last'."
)


def _render(draw: Callable[[Console], None]) -> str:
    console = Console(file=io.StringIO(), width=120, color_system=None, record=True, soft_wrap=True)
    draw(console)
    return console.export_text().rstrip() + "\n"


def build_server(  # noqa: PLR0915 - one nested function per MCP tool
    store: RunStore,
    *,
    allow_run: bool = False,
    eval_runner: Callable[[str, str | None, str | None, str | None, int], Awaitable[str]]
    | None = None,
) -> MCPServer:
    """Create the MCP server for ``store``."""
    server: MCPServer = MCPServer("forkpoint", version=__version__, instructions=INSTRUCTIONS)

    def events(run: str) -> tuple[str, list[Event]]:
        try:
            run_id = store.resolve_id(run)
            return run_id, store.read_events(run_id)
        except RunNotFoundError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    def list_runs(status: str | None = None, model: str | None = None, limit: int = 20) -> str:
        """List recorded runs, newest first, with status, steps, tokens and cost.

        Args:
            status: Only runs with this status, e.g. completed, error, max_steps, crashed.
            model: Only runs whose model contains this text.
            limit: Maximum number of runs (1-200).
        """
        found = store.list_runs(status=status, model=model, limit=max(1, min(limit, 200)))
        if not found:
            return "No matching runs."
        return _render(lambda c: c.print(runs_table(found)))

    @server.tool()
    def get_run(run: str) -> str:
        """Show a run step by step: model replies, tool calls, results, policy decisions.

        Args:
            run: Run id, unique prefix, 6-character suffix, or 'last'.
        """
        run_id, evs = events(run)
        summary = store.get_run(run_id)
        return _render(lambda c: render_run(c, summary, evs))

    @server.tool()
    def get_step(run: str, step: int) -> str:
        """Show one step of a run in full (untruncated text and tool output).

        Args:
            run: Run id, unique prefix, 6-character suffix, or 'last'.
            step: Step number, starting at 1.
        """
        run_id, evs = events(run)
        summary = store.get_run(run_id)
        return _render(lambda c: render_run(c, summary, evs, step=step))

    @server.tool(name="diff_runs")
    def diff_runs_tool(run_a: str, run_b: str) -> str:
        """Compare two runs step by step and show where they first differ.

        Args:
            run_a: First run.
            run_b: Second run.
        """
        _, a = events(run_a)
        _, b = events(run_b)
        return _render(lambda c: render_diff(c, diff_runs(a, b)))

    @server.tool()
    def search_events(
        query: str, run: str | None = None, event_type: str | None = None, limit: int = 20
    ) -> str:
        """Find events whose content mentions ``query`` (case-insensitive).

        Args:
            query: Text to look for, e.g. a file name, an error message or a tool name.
            run: Only search this run.
            event_type: Only this event type, e.g. tool.result, error, policy.decision.
            limit: Maximum number of matches (1-100).
        """
        if not query.strip():
            raise ToolError("query must not be empty")
        needle = query.lower()
        limit = max(1, min(limit, MAX_SEARCH_RESULTS))
        run_ids = [events(run)[0]] if run else [r.id for r in store.list_runs(limit=200)]
        matches: list[str] = []
        for run_id in run_ids:
            for line in store.events_path(run_id).read_text(encoding="utf-8").splitlines():
                if needle not in line.lower():
                    continue
                try:
                    event = Event.model_validate_json(line)
                except ValueError:
                    continue
                if event_type and event.type.value != event_type:
                    continue
                text = json.dumps(event.payload, ensure_ascii=False)
                at = text.lower().find(needle)
                if at < 0:
                    continue  # matched only in the envelope (e.g. the run id)
                start = max(0, at - _SNIPPET // 2)
                snippet = text[start : start + _SNIPPET].replace("\n", " ")
                where = f"{run_id} · step {event.step} · seq {event.seq} · {event.type.value}"
                matches.append(f"{where}: …{snippet}…")
                if len(matches) >= limit:
                    return "\n".join(matches) + f"\n[stopped at {limit} matches]"
        return "\n".join(matches) if matches else f"No events mention {query!r}."

    @server.tool()
    async def replay_run(run: str, strict: bool = True) -> str:
        """Replay a run through the current code with zero model calls; report if it matches.

        Args:
            run: Run id, unique prefix, 6-character suffix, or 'last'.
            strict: Stop at the first request that differs (otherwise list drift as warnings).
        """
        _, evs = events(run)
        report = await replay_events(evs, strict=strict)
        lines = [f"{'identical' if report.identical else 'DIFFERENT'}: {report.summary}"]
        if report.mismatch:
            lines.append(report.mismatch)
        lines += [f"drift: {w}" for w in report.warnings]
        return "\n".join(lines)

    if allow_run and eval_runner is not None:
        runner = eval_runner

        @server.tool()
        async def run_eval(
            bench: str,
            models: str | None = None,
            task: str | None = None,
            tag: str | None = None,
            trials: int = 1,
        ) -> str:
            """Run an eval suite (calls real models and costs money) and return the report.

            Args:
                bench: Path to a task folder or a folder of tasks.
                models: Comma-separated models; default is the configured default model.
                task: Only task ids matching this glob.
                tag: Only tasks with this tag, e.g. smoke.
                trials: Runs per task per model (1-5).
            """
            try:
                return await runner(bench, models, task, tag, max(1, min(trials, 5)))
            except Exception as exc:
                raise ToolError(f"{type(exc).__name__}: {exc}") from exc

    @server.resource("forkpoint://runs", name="runs", mime_type="application/json")
    def runs_resource() -> str:
        """The 50 most recent runs as JSON."""
        return json.dumps([r.model_dump(mode="json") for r in store.list_runs(limit=50)], indent=2)

    @server.resource("forkpoint://runs/{run_id}", name="run", mime_type="application/json")
    def run_resource(run_id: str) -> str:
        """One run's summary as JSON."""
        try:
            return store.get_run(run_id).model_dump_json(indent=2)
        except RunNotFoundError as exc:
            raise ResourceError(str(exc)) from exc

    @server.resource(
        "forkpoint://runs/{run_id}/events", name="run-events", mime_type="application/x-ndjson"
    )
    def events_resource(run_id: str) -> str:
        """One run's full event log (JSONL)."""
        try:
            return store.events_path(store.resolve_id(run_id)).read_text(encoding="utf-8")
        except RunNotFoundError as exc:
            raise ResourceError(str(exc)) from exc

    return server
