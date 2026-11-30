# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- M4: `rewind replay` — re-runs the real loop from a recording with zero model calls and checks every request fingerprint (strict / lenient).
- M4: `rewind fork RUN --at N` with `--model/--prompt/--policy/--max-steps`; files restored from per-step git snapshots.
- M4: `rewind diff A B` and `rewind show RUN --step N --files`.
- M4: committed replay fixtures that CI replays strictly; `scripts/record_fixtures.py`.
- M4: home directory redacted to `~` in recorded logs.
- M3: every run recorded as a redacted, append-only event log (`runs/<id>.jsonl`) with summaries in SQLite.
- M3: `rewind runs`, `rewind show RUN [--step N]`, `rewind export RUN [-o FILE]`; `rewind run --no-record`.
- M3: trace format documented in `docs/trace-format.md`.
- M2: workspace tools (`read_file`, `write_file`, `edit_file`, `list_dir`, `grep`, `run_shell`) confined to a workspace.
- M2: `workdir` and `docker` sandboxes; the original repo is never modified.
- M2: YAML policy engine (allow / ask / deny) with shell allow/deny lists, protected paths and terminal approvals.
- M2: cost, wall-clock and token budgets; `rewind run --repo/--sandbox/--policy/--max-cost/--max-time`.
- M2: `coding_v1` system prompt and `examples/demo-repo`.
- M1: provider-neutral agent loop (`run_agent`) with parallel tool calls, step limits and cost tracking.
- M1: Anthropic, OpenAI and Ollama providers; `provider:model` routing; built-in Claude prices.
- M1: `@tool` decorator that builds JSON schemas from type hints and docstrings; `ToolRegistry`.
- M1: `rewind run` with demo `calculator` and `current_time` tools.
- M0: package scaffold, `rewind` CLI skeleton, settings loading, CI.
