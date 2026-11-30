# Rewind

**A flight recorder for AI agents.** An open-source agent harness where every run is recorded, can be replayed exactly, forked from any step, and checked in CI.

> 🚧 Pre-alpha. Works today (M1–M6): an agent that edits and tests a project inside a sandbox behind a policy, uses tools from MCP servers, survives long tasks with compaction, and records every run, **replayable with zero model calls, forkable from any step, and diffable**, plus **evals with a 30-task benchmark and a GitHub Action that blocks quality regressions**. Runs are available to Claude Code and other MCP clients (`rewind mcp`), exportable to any OpenTelemetry backend, and browsable in a local web viewer (`rewind ui`).

- Design spec: [docs/specs/2026-11-30-rewind-design.md](docs/specs/2026-11-30-rewind-design.md)
- Task breakdown and milestones: [docs/tasks.md](docs/tasks.md)

## Try it

```bash
uv sync
export ANTHROPIC_API_KEY=...
uv run rewind run "The tests fail. Find and fix the bug." --repo examples/demo-repo
```

Rewind copies the repo to a sandbox, lets the agent read, edit and run tests there, asks before risky shell commands, and blocks things like `git push`. Your original folder is never touched.

```bash
uv run rewind runs          # every recorded run
uv run rewind show last     # step by step: model replies, tool calls, policy decisions
uv run rewind replay last   # same run through today's code, 0 model calls: identical?
uv run rewind fork last --at 3 --model openai:gpt-example   # same history, new model from step 3
uv run rewind diff <run-a> <run-b>                          # where did they go different ways?
uv run rewind ui                                            # the same, in a web viewer
```

Evals:

```bash
uv run rewind eval bench/ --models claude-opus-5-5 --trials 3 --output results/
uv run rewind eval bench/ --compare bench/baseline.json --fail-under 5   # exit 1 on regression
```

The 30-task benchmark, metrics (pass rate, pass^k, pass@k) and the CI Action: [docs/evals.md](docs/evals.md).

Use it from Claude Code, or send traces to Jaeger, Langfuse or Phoenix:

```bash
claude mcp add rewind -- uv --directory /path/to/rewind run rewind mcp
uv run rewind export last --format otlp --endpoint http://localhost:4318
```

Details: [docs/mcp-and-otel.md](docs/mcp-and-otel.md).

How replay works and its limits: [docs/replay.md](docs/replay.md). Compaction, project notes (`REWIND.md`) and MCP servers (`--mcp-config`): [docs/context-and-mcp.md](docs/context-and-mcp.md).

## Planned

```
rewind run "make the tests pass" --repo ./demo   # run + record an agent
rewind replay <run-id>                           # exact replay, zero LLM calls
rewind fork <run-id> --at 7 --model <other>      # branch from step 7
rewind diff <run-a> <run-b>                      # where did they diverge?
rewind eval bench/ --models a,b,c                # benchmark table
rewind mcp                                       # expose runs over MCP
rewind ui                                        # web trace viewer
```

## Development

```bash
uv sync
uv run rewind --help
uv run pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

MIT licensed.
