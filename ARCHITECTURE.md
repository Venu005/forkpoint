# Architecture

The full design is in [docs/specs/2026-11-30-forkpoint-design.md](docs/specs/2026-11-30-forkpoint-design.md). This file tracks what actually exists in the code.

## Today (M8)

```
forkpoint run "task" --repo X
   │  prepare_workspace(X, workdir|docker|none) ──▶ Workspace (copy of X)
   ▼
run_recorded ──▶ Recorder ──▶ RunStore (runs.db + runs/<id>.jsonl)
   │                ▲  wraps provider + tools, listens to the gate
   ▼                │
loop.run_agent ──▶ RecordingProvider ──▶ Provider.complete ──▶ Anthropic / OpenAI / Ollama
   │
   └──▶ RecordingTools ──▶ GuardedTools.execute ──▶ Policy.decide ──▶ allow / ask (Approver) / deny
                                       │
                                       └──▶ ToolRegistry.execute ──▶ workspace tools ──▶ LocalShell | DockerShell
```

| Module | Role |
|---|---|
| `forkpoint.models` | Frozen Pydantic types shared by everything: `Message`, blocks, `Usage`, `ProviderResponse`, `RunResult` |
| `forkpoint.loop` | `run_agent()`: ask the model, run requested tools in parallel, repeat; `RunConfig`; `LoopObserver` hooks |
| `forkpoint.providers` | `Provider` protocol, `parse_model()` routing (`provider:model`), `create_provider()` |
| `forkpoint.providers.anthropic` | Claude via the official SDK; keeps thinking blocks opaque and sends them back unchanged |
| `forkpoint.providers.openai` | OpenAI Chat Completions, plus `OllamaProvider` for local models |
| `forkpoint.providers.pricing` | Built-in Anthropic prices, `config.toml` overrides, `cost_usd()` |
| `forkpoint.providers.fake` | `FakeProvider` with scripted responses, for tests |
| `forkpoint.tools` | `@tool` decorator (schema from type hints + docstring) and `ToolRegistry` |
| `forkpoint.tools.demo` | Safe `calculator` and `current_time` demo tools |
| `forkpoint.tools.workspace` | `read_file`, `write_file`, `edit_file`, `list_dir`, `grep`, `run_shell`, all confined to the workspace |
| `forkpoint.sandbox.workspace` | `Workspace.resolve()` (the one place paths are checked) and `prepare_workspace()` |
| `forkpoint.sandbox.shell` | `LocalShell` (minimal env, process-group kill) and `DockerShell` (no network, dropped caps, limits) |
| `forkpoint.policy` | `Policy` (YAML rules, `default_policy.yaml`), `GuardedTools` gate, `Approver` protocol |
| `forkpoint.prompts` | Versioned system prompts (`coding_v1.md`) |
| `forkpoint.context.window` | Context window table, token estimates |
| `forkpoint.context.compaction` | `compact()`: summary replaces older turns; kept turns lose thinking blocks; `COMPACTION_CALL` marks the summary request |
| `forkpoint.context.memory` | `FORKPOINT.md` / `AGENTS.md` project notes appended to the system prompt |
| `forkpoint.evals.task` | `task.yaml` format (`EvalTask`, check types, budgets), `load_suite` |
| `forkpoint.evals.checks` | Deterministic checks, `LLMJudge`, workspace diff |
| `forkpoint.evals.runner` | `run_suite`: task x model x trial, own sandbox each, recorded, concurrent |
| `forkpoint.evals.report` | `TrialResult`, per-model metrics (pass rate, pass^k, pass@k, cost, p50/p95), Markdown |
| `forkpoint.evals.baseline` | `Baseline`, `compare()` regression gate |
| `forkpoint.mcp_server.server` | `build_server()`: MCP tools and resources over the run store (read-only unless `allow_run`) |
| `forkpoint.ui.api` | FastAPI viewer backend: `/api` JSON (`run_view()` shapes steps server-side) + the built SPA |
| `ui/web/` | React + TypeScript + Vite viewer (runs, timeline, compare, evals), built into `forkpoint/ui/static/` |
| `forkpoint.otel.exporter` | `emit_spans()` / `export_run()`: recorded events → GenAI-convention spans → OTLP/HTTP |
| `forkpoint.tools.mcp` | `MCPToolset` (stdio + streamable HTTP), `load_mcp_config`, safe `<server>__<tool>` names |
| `forkpoint.record.events` | `Event`, `EventType`, `canonical_json()`, `content_hash()` |
| `forkpoint.record.redact` | `Redactor`: known secret values + credential patterns → `[REDACTED]` |
| `forkpoint.record.store` | `RunStore`: SQLite summaries + JSONL event logs; id lookup by prefix/suffix/`last` |
| `forkpoint.record.recorder` | `Recorder`, `RecordingProvider`, `RecordingTools`, `run_recorded()` |
| `forkpoint.record.view` | Rich rendering for `forkpoint runs` / `forkpoint show` / `forkpoint diff` |
| `forkpoint.replay.cassette` | `Cassette` (run rebuilt from events), `CassetteProvider` / `CassetteTools` (feed the real loop; fingerprint checks; live hand-over for forks) |
| `forkpoint.replay.replayer` | `replay_events()` → `ReplayReport` |
| `forkpoint.replay.fork` | `resolve_source`, `plan_fork`, `restore_workspace`, `run_fork` |
| `forkpoint.replay.snapshot` | `WorkspaceSnapshots`: per-run bare git repo of workspace states |
| `forkpoint.replay.diff` | `diff_runs()` → `RunDiff` (aligned steps, first divergence, outcomes) |
| `forkpoint.errors` | `ForkpointError` hierarchy: `ConfigError`, `ProviderError`, `UnknownModelError` |
| `forkpoint.cli` | Typer app; `run` works, other commands are stubs naming their milestone |
| `forkpoint.config` | `Settings` from env vars > `$FORKPOINT_HOME/config.toml` > defaults |

### Design rules
- The loop never sees SDK objects; providers translate both ways.
- Tool problems (unknown tool, bad arguments, exceptions) become error results the model can read; only provider failures end a run.
- Tool specs are sorted by name so requests stay byte-stable for prompt caching.
- Guardrails are code, not prompt text: paths are confined in `Workspace.resolve()`, every call passes the policy gate, and budgets are enforced by the loop.
- The sandbox is the security boundary. The shell allow/deny lists split commands on `; && || |` and look inside `sh -c`, but they are a guardrail against mistakes, not protection from a determined attacker. Use `--sandbox docker` for untrusted tasks.
- Replay feeds the *real* loop from a recording, and one `fingerprint_request()` is shared by recorder and replayer, so recorded runs double as regression tests (`tests/fixtures/runs/`). Details in [docs/replay.md](docs/replay.md).
- Observability is built from the recording, not added to the loop: OTel spans and the MCP server both read the event log. Details in [docs/mcp-and-otel.md](docs/mcp-and-otel.md).
- Every benchmark task ships a reference solution; CI proves each task fails untouched and passes when solved, so the benchmark itself is tested. Details in [docs/evals.md](docs/evals.md).
- Compaction follows the append-only rule current Claude models enforce on histories with thinking blocks; replay repeats recorded compaction decisions. Details in [docs/context-and-mcp.md](docs/context-and-mcp.md).
- Recording is a wrapper, not a loop feature: the loop has no idea it is being recorded. The trace format is in [docs/trace-format.md](docs/trace-format.md).
- Shell commands get a minimal environment: API keys and cloud credentials are never visible to them.

## Planned layers

Agent loop → providers / tools / context → recorder → run store → replay, fork, diff → evals, MCP server, OTel export, viewer UI. See spec §5 for the diagram and the milestone list in [docs/tasks.md](docs/tasks.md).

## Configuration

| Setting | Env var | `config.toml` key | Default |
|---|---|---|---|
| Data directory | `FORKPOINT_HOME` | n/a | `~/.forkpoint` |
| Default model | `FORKPOINT_DEFAULT_MODEL` | `default_model` | `claude-opus-5-5` |
| Eval judge model | `FORKPOINT_JUDGE_MODEL` | `judge_model` | `claude-opus-5-5` |
| Anthropic key | `ANTHROPIC_API_KEY` | `anthropic_api_key` | none |
| OpenAI key | `OPENAI_API_KEY` | `openai_api_key` | none |
| Ollama host | `OLLAMA_HOST` | `ollama_host` | `http://localhost:11434` |
| OTel endpoint | `FORKPOINT_OTEL_ENDPOINT` | `otel_endpoint`, `[otel_headers]` | none (no export) |
| Custom prices | n/a | `[pricing."provider:model"]` with `input`, `output`, `cache_read` (USD per 1M tokens) | Anthropic built in |

Model strings: `claude-*` (Anthropic), or `anthropic:<id>`, `openai:<id>`, `ollama:<id>`.
