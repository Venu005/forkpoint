# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- M8: `rewind ui` web viewer (FastAPI + React/TypeScript/Vite): runs list, step timeline with policy decisions, compactions and per-step file diffs, compare view, one-click replay, eval reports; live updates for running runs.
- M8: `rewind eval` saves reports to `$REWIND_HOME/evals/` for the viewer.

- M7: `rewind mcp` (stdio / `--http`): MCP tools `list_runs`, `get_run`, `get_step`, `diff_runs`, `search_events`, `replay_run`, and `run_eval` with `--allow-run`; `rewind://runs` resources.
- M7: OpenTelemetry export following the GenAI conventions: `rewind export --format otlp`, automatic export via `otel_endpoint`; Jaeger example.
- M7: `python -m rewind`.
- M6: `rewind eval` with task.yaml format, 7 check types, LLM judge, per-model metrics (pass rate, pass^k, pass@k, cost, latency), Markdown/JSON reports, baselines and `--fail-under` regression gate.
- M6: 30-task benchmark with reference solutions, validated in CI (fails untouched, passes solved).
- M6: reusable GitHub Action (`action/`) and an eval workflow that comments on PRs.
- M5: compaction — older turns summarized near the context limit, shaped for current Claude models' history-editing check; recorded and replayable.
- M5: `REWIND.md` / `AGENTS.md` project notes added to the system prompt.
- M5: MCP client (stdio + streamable HTTP) with `--mcp-config`; MCP tools policed, recorded and replayed like built-ins; policy tool-name globs.
- M5: `--context-window`, `--no-compaction`; compaction replay fixture.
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

### Fixed
- Benchmark checks disable pytest plugin auto-loading so results don't depend on the host environment; command check details show the end of stdout instead of unrelated stderr warnings.
