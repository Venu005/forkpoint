# Forkpoint

**An agent harness where every run is recorded, can be replayed exactly with zero model calls,
forked from any step with its files restored, and checked in CI.**

```bash
forkpoint run "The tests fail. Find and fix the bug." --repo examples/demo-repo
forkpoint replay last                          # same run through today's code: identical?
forkpoint fork last --at 3 -m openai:gpt-x     # same history and files, new model from step 3
forkpoint diff <run-a> <run-b>                 # where did they go different ways?
forkpoint eval bench/ --trials 3               # pass rate, pass^k, cost, on a 30-task benchmark
forkpoint ui                                   # all of it in a web viewer
```

## What's in the box

| Area | What you get |
|---|---|
| **Harness** | A provider-neutral agent loop (Claude, OpenAI, Ollama), file and shell tools, MCP tools, compaction for long tasks, `FORKPOINT.md` project notes |
| **Safety** | Workspace copy or Docker sandbox; a policy engine (allow / ask / deny) that checks every part of a shell command; terminal approvals; cost, time and token budgets |
| **Recording** | A redacted, append-only event log per run ([trace format](trace-format.md)) |
| **Replay, fork, diff** | Exact replay through the real loop; forks that restore the workspace files of the chosen step; step-by-step diffs ([guide](replay.md)) |
| **Evals** | A task format, deterministic checks plus an LLM judge, pass^k and pass@k, baselines and a regression gate, a reusable GitHub Action, and a 30-task benchmark that is itself tested ([guide](evals.md)) |
| **Integrations** | MCP server for Claude Code and other clients; OpenTelemetry export to Jaeger, Langfuse, Phoenix and more ([guide](mcp-and-otel.md)) |
| **Viewer** | A local web app for runs, timelines, diffs, replay and eval reports ([guide](viewer.md)) |

## Install

Forkpoint isn't on PyPI yet. From a checkout:

```bash
git clone https://github.com/Venu005/forkpoint.git && cd forkpoint
uv sync
export ANTHROPIC_API_KEY=...
uv run forkpoint run "The tests fail. Find and fix the bug." --repo examples/demo-repo
```

The [getting started guide](getting-started.md) walks through every feature step by step.

**How it works:** the [concept pages](concepts/index.md) explain the architecture, with
diagrams: the agent loop, safety layers, recording, replay and fork, context engineering,
evals, observability, and the design trade-offs.
