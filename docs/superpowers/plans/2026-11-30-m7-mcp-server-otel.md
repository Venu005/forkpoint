# M7 MCP Server + OpenTelemetry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Forkpoint plugs into tools people already use: any MCP client (Claude Code, Claude Desktop, Cursor) can browse, explain, diff and replay recorded runs; any OpenTelemetry backend (Jaeger, Langfuse, Phoenix...) can receive runs as traces.

**Spec:** [../../specs/2026-11-30-forkpoint-design.md](../../specs/2026-11-30-forkpoint-design.md) §5.10–5.11; tasks M7.1–M7.7 in [../../tasks.md](../../tasks.md)

## Global Constraints
- The MCP server is **read-only by default**: listing, showing, diffing, searching and replaying (replay makes no model calls). `run_eval`, which spends money, exists only with `--allow-run`.
- Tool output reuses the CLI renderers (plain text), so MCP clients see what `forkpoint show` shows.
- OTel export is built from the **recorded events** (post-hoc), so any past run can be exported, timings come from the event timestamps, and live runs need no tracing code in the loop.
- Spans follow the OpenTelemetry GenAI semantic conventions (`gen_ai.*`): one `invoke_agent` root span, `chat {model}` spans for model calls, `execute_tool {name}` spans for tools. Message content is **not** exported (traces often leave the machine); ids, models, tokens, finish reasons, tool names, policy outcomes and errors are.
- Auto-export after every recorded run when `otel_endpoint` is set (config or `FORKPOINT_OTEL_ENDPOINT`); failures warn, never break a run.

## Review Focus
1. Unknown or ambiguous run id in an MCP tool → a clear tool error, not a server crash.
2. `search_events` across many runs → bounded result count; truncated snippets.
3. A crashed or interrupted run (no `run.end`) → exports with the root span ended at the last event and an error status.
4. An unreachable OTLP endpoint → a warning; the run is still recorded.
5. Model calls that failed (`error` event) → `chat` span with error status.

## Tasks
1. `mcp_server/server.py`: `build_server(store, *, allow_run, eval_runner)` with tools `list_runs`, `get_run`, `get_step`, `diff_runs`, `search_events`, `replay_run`, optional `run_eval`; resources `forkpoint://runs`, `forkpoint://runs/{run_id}`, `forkpoint://runs/{run_id}/events`.
2. CLI `forkpoint mcp [--http PORT] [--allow-run]`; `python -m forkpoint`.
3. `otel/exporter.py`: `spans_from_events(events, tracer)`, `export_run(events, endpoint|exporter)`.
4. CLI `export --format otlp [--endpoint URL]`; `Settings.otel_endpoint` auto-export; `examples/otel/docker-compose.yml` (Jaeger).
5. *(Stretch, deferred)* M7.7 importer of foreign OTel traces: moved to v2 ideas.
