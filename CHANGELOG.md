# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed
- **Renamed from Rewind to Forkpoint** (package `forkpoint`, command `forkpoint`, data folder `~/.forkpoint`, `FORKPOINT_*` settings, `FORKPOINT.md` notes): an established project already uses the Rewind name, CLI command and data folder.
- `forkpoint.__version__` now comes from the package metadata (single source: `pyproject.toml`).

### Added
- M9: release workflow (trusted publishing to PyPI after a clean-environment wheel smoke test), MkDocs Material docs site with a strict build, README rewrite, `SECURITY.md`, issue and PR templates.
- M8: `forkpoint ui` web viewer (FastAPI + React/TypeScript/Vite): runs list, step timeline with policy decisions, compactions and per-step file diffs, compare view, one-click replay, eval reports; live updates for running runs.
- M8: `forkpoint eval` saves reports to `$FORKPOINT_HOME/evals/` for the viewer.

- M7: `forkpoint mcp` (stdio / `--http`): MCP tools `list_runs`, `get_run`, `get_step`, `diff_runs`, `search_events`, `replay_run`, and `run_eval` with `--allow-run`; `forkpoint://runs` resources.
- M7: OpenTelemetry export following the GenAI conventions: `forkpoint export --format otlp`, automatic export via `otel_endpoint`; Jaeger example.
- M7: `python -m forkpoint`.
- M6: `forkpoint eval` with task.yaml format, 7 check types, LLM judge, per-model metrics (pass rate, pass^k, pass@k, cost, latency), Markdown/JSON reports, baselines and `--fail-under` regression gate.
- M6: 30-task benchmark with reference solutions, validated in CI (fails untouched, passes solved).
- M6: reusable GitHub Action (`action/`) and an eval workflow that comments on PRs.
- M5: compaction — older turns summarized near the context limit, shaped for current Claude models' history-editing check; recorded and replayable.
- M5: `FORKPOINT.md` / `AGENTS.md` project notes added to the system prompt.
- M5: MCP client (stdio + streamable HTTP) with `--mcp-config`; MCP tools policed, recorded and replayed like built-ins; policy tool-name globs.
- M5: `--context-window`, `--no-compaction`; compaction replay fixture.
- M4: `forkpoint replay` — re-runs the real loop from a recording with zero model calls and checks every request fingerprint (strict / lenient).
- M4: `forkpoint fork RUN --at N` with `--model/--prompt/--policy/--max-steps`; files restored from per-step git snapshots.
- M4: `forkpoint diff A B` and `forkpoint show RUN --step N --files`.
- M4: committed replay fixtures that CI replays strictly; `scripts/record_fixtures.py`.
- M4: home directory redacted to `~` in recorded logs.
- M3: every run recorded as a redacted, append-only event log (`runs/<id>.jsonl`) with summaries in SQLite.
- M3: `forkpoint runs`, `forkpoint show RUN [--step N]`, `forkpoint export RUN [-o FILE]`; `forkpoint run --no-record`.
- M3: trace format documented in `docs/trace-format.md`.
- M2: workspace tools (`read_file`, `write_file`, `edit_file`, `list_dir`, `grep`, `run_shell`) confined to a workspace.
- M2: `workdir` and `docker` sandboxes; the original repo is never modified.
- M2: YAML policy engine (allow / ask / deny) with shell allow/deny lists, protected paths and terminal approvals.
- M2: cost, wall-clock and token budgets; `forkpoint run --repo/--sandbox/--policy/--max-cost/--max-time`.
- M2: `coding_v1` system prompt and `examples/demo-repo`.
- M1: provider-neutral agent loop (`run_agent`) with parallel tool calls, step limits and cost tracking.
- M1: Anthropic, OpenAI and Ollama providers; `provider:model` routing; built-in Claude prices.
- M1: `@tool` decorator that builds JSON schemas from type hints and docstrings; `ToolRegistry`.
- M1: `forkpoint run` with demo `calculator` and `current_time` tools.
- M0: package scaffold, `forkpoint` CLI skeleton, settings loading, CI.

### Fixed
- A baseline comparison of a subset run (e.g. the smoke tasks) used the whole suite's pass rate; it now uses the baseline's pass rate on the same tasks. The PR eval workflow now uses `openai:gpt-5.4-mini` with `openai:gpt-5.5` as judge, matching the committed baseline (needs an `OPENAI_API_KEY` secret).
- Evals with `llm_judge` checks counted a judge that couldn't be reached (for example no Anthropic key while evaluating OpenAI models) as the agent's wrong answer. The judge is now checked with one tiny request before any trial runs, and the eval stops with a clear message if it can't be used. A check that breaks on its own is categorised as `error`, not `wrong`. The judge can be set once with `judge_model` in `config.toml` (or `FORKPOINT_JUDGE_MODEL`).
- Eval results depended on the user's PATH: with a global install, checks failed with `python: command not found`. The agent and the grader now use Forkpoint's own Python (pytest is now a dependency), and grading always runs on the host.
- Square brackets in tool output, approval prompts and error messages were swallowed as terminal style tags (e.g. `list[str]` showed as `list`, and the prompt as `Allow? es / o / lways`).
- The demo repo's `FORKPOINT.md` tells the agent how to run its tests; `uvx pytest` is on the default shell allowlist.
- `fork`, `show --files` and the viewer's Files button failed with "workspace no longer exists" when Forkpoint's data folder is inside your home folder: recorded paths store the home folder as `~`, which is now expanded when read back (`local_path()`).
- Benchmark checks disable pytest plugin auto-loading so results don't depend on the host environment; command check details show the end of stdout instead of unrelated stderr warnings.
