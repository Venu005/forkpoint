# Rewind

**A flight recorder for AI agents.** An open-source agent harness where every run is recorded, can be replayed exactly, forked from any step, and checked in CI.

> 🚧 Pre-alpha. Works today (M1–M3): an agent that edits and tests a project inside a sandbox behind a policy, with every run recorded (`rewind runs`, `rewind show`). Replay, fork and evals are next.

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
```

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
