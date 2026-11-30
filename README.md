# Rewind

**A flight recorder for AI agents.** An open-source agent harness where every run is recorded, can be replayed exactly, forked from any step, and checked in CI.

> 🚧 Pre-alpha. M0 (foundations) is done; the commands below are stubs until their milestone lands.

- Design spec: [docs/specs/2026-11-30-rewind-design.md](docs/specs/2026-11-30-rewind-design.md)
- Task breakdown and milestones: [docs/tasks.md](docs/tasks.md)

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
