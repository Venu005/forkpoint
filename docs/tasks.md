# Forkpoint: task breakdown

Spec: [specs/2026-11-30-forkpoint-design.md](specs/2026-11-30-forkpoint-design.md)

Each milestone is about **one weekend** and ends with something you can **demo**. Don't start a milestone until the previous one's "Done when" list is all ticked. Each task has an id (e.g. `M2.3`), so commits and issues can reference it.

| # | Milestone | You can demo… | Main skill shown |
|---|---|---|---|
| M0 | Repo foundations | `uv run forkpoint --help`, CI green | Python project hygiene |
| M1 | Agent loop + providers | Agent answers questions using a tool, on 3 models | Harness core |
| M2 | Tools, sandbox, guardrails | Agent fixes a bug in a copied repo; dangerous commands blocked | Guardrails |
| M3 | Recorder + run store | `forkpoint runs`, `forkpoint show 12` | Tracing |
| M4 | Replay, fork, diff ⭐ | Replay a run with zero LLM calls; fork with another model; diff | **Differentiator** |
| M5 | Context + MCP client | Long task survives compaction; agent uses an external MCP server | Context eng., MCP |
| M6 | Evals + CI Action ⭐ | Benchmark table across 3 models; PR blocked on regression | **Evals in CI** |
| M7 | MCP server + OTel | Claude Code asks "why did run 42 fail?"; traces in Jaeger | MCP server, OTel |
| M8 | Viewer UI | Web timeline + diff view | Product / full-stack |
| M9 | Launch | README, GIF, blog post, PyPI release | Communication |

**What you have at the end:** a published PyPI package, a public repo with green CI, a benchmark table across 3 models, a demo GIF, a blog post, and an interview story for each of the four skills hiring managers ask about.

---

## M0: Repo foundations
**Goal:** a clean, professional base so everything after it looks good.

- [x] **M0.1** `git init`, MIT `LICENSE`, `.gitignore`, `README.md` stub with a one-line pitch.
- [x] **M0.2** `uv init --package`, `src/forkpoint/` layout, Python 3.12, `pyproject.toml` with a `forkpoint` console script.
- [x] **M0.3** Dev tooling: `ruff` (lint + format), `mypy --strict` on `src/`, `pytest`, `pre-commit`.
- [x] **M0.4** `typer` CLI skeleton with every v1 command stubbed (`run`, `runs`, `show`, `replay`, `fork`, `diff`, `eval`, `export`, `mcp`, `ui`), each printing "not implemented yet".
- [x] **M0.5** Config loading: `~/.forkpoint/config.toml` + env vars (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OLLAMA_HOST`), with pydantic-settings.
- [x] **M0.6** GitHub Actions `ci.yml`: lint, type-check, test on 3.12 and 3.13.
- [x] **M0.7** `CONTRIBUTING.md` and an `ARCHITECTURE.md` that links to the spec.

**Done when:** `uv run forkpoint --help` lists all commands; CI is green on the first push.
**You learn:** modern Python packaging (`uv`, src layout, entry points).

---

## M1: Agent loop + providers
**Goal:** a working agent loop on three models, with no framework.

- [x] **M1.1** `models.py`: frozen Pydantic models for `Message`, `TextBlock`, `ToolCall`, `ToolResult`, `ProviderBlock` (opaque blocks such as Claude thinking, sent back unchanged), `Usage`, `ProviderResponse`, `GenerationConfig`, `RunResult`, `StopReason`. (`events.py` is kept for the M3 event log.)
- [x] **M1.2** `providers/base.py`: `Provider` protocol, `async complete(messages, tools, config) -> ProviderResponse`.
- [x] **M1.3** `providers/anthropic.py`: messages + tool use + usage → normalised response; effort via `output_config`; server-side refusal fallbacks on supported models.
- [x] **M1.4** `providers/openai.py`: chat completions / tool calls → same normalised response.
- [x] **M1.5** `OllamaProvider` (in `providers/openai.py`): the OpenAI provider with a local base URL.
- [x] **M1.6** `providers/pricing.py`: per-model input and output price table; `cost(usage, model)`.
- [x] **M1.7** Retries: both official SDKs already retry 408/409/429/5xx and connection errors with backoff, so Forkpoint configures `max_retries=5` instead of re-implementing it, and maps the final failure to `ProviderError(retryable=...)`. Recording each retry as an event moves to M3.
- [x] **M1.8** `tools/registry.py`: `@tool` decorator → JSON schema from type hints and docstring; registry lookup; argument validation; turn exceptions into error results the model can read.
- [x] **M1.9** `loop.py`: the `while` loop with `max_steps` and stop reasons; returns `RunResult` with totals.
- [x] **M1.10** `FakeProvider` for tests (scripted responses), plus loop tests: normal finish, max steps, malformed tool args, tool raises, unknown tool.
- [x] **M1.11** `forkpoint run "<task>" --model M` with demo tools (`calculator`, `current_time`), live tool activity and a cost summary. Token streaming moves to M8 (the UI), since non-streaming responses are simpler to record and replay.

**Done when:** the same prompt works on Anthropic, OpenAI and Ollama; loop tests pass with no network.
**Status:** code and offline tests done (105 tests, 97% coverage). The live check (`uv run pytest -m live`) still needs API keys / a local Ollama.
**You learn:** how tool calling really works across providers, and how they differ.

---

## M2: Tools, sandbox, guardrails
**Goal:** the agent can work on a real repo, safely.

- [x] **M2.1** Built-in tools: `read_file`, `write_file`, `edit_file` (exact string replace, must match once), `list_dir`, `grep`, `run_shell`. (`finish(summary)` dropped: ending the turn already signals completion, and the final message is the summary.)
- [x] **M2.2** Tool output truncation (config size, default 20k chars) with a "truncated, N chars omitted" note.
- [x] **M2.3** `policy/policy.py`: load `policy.yaml`; rules per tool `allow|ask|deny`; path allow-globs; shell allowlist and denylist (deny `rm -rf /`, `curl | sh`, `git push`, etc. by default).
- [x] **M2.4** `policy/sandbox.py` with `workdir` mode: copy `--repo` to a temp dir, confine file tools to it (resolve symlinks, block `..` escapes).
- [x] **M2.5** `docker` sandbox mode: `run_shell` runs in a container with `--network none` and the workdir mounted.
- [x] **M2.6** `policy/budgets.py`: `max_cost_usd`, `max_wall_seconds`, `max_tokens`, checked every step.
- [x] **M2.7** Human approval for `ask` tools: CLI prompt showing the tool and its arguments (y / n / always for this run).
- [x] **M2.8** System prompt v1 for the coding agent (keep it in `prompts/coding_v1.md`, versioned).
- [x] **M2.9** Tests: path escape attempts, denied commands, budget stops, approval flow (approval mocked).
- [x] **M2.10** `examples/demo-repo/`: a tiny Python project with one failing test, for demos.

**Done when:** `forkpoint run "make the tests pass" --repo examples/demo-repo --sandbox workdir` fixes the bug, the original repo is untouched, and a `git push` attempt is denied with a clear message.
**Status:** done. The full flow is tested end-to-end with a scripted model (real file edits, real `pytest` in the sandbox copy, `git push` blocked). Docker's real-container test runs where a Docker daemon is available (CI).
**You learn:** why guardrails are structural (code), not prompts, which is a common interview topic.

---

## M3: Recorder + run store
**Goal:** every run is fully recorded and searchable.

- [x] **M3.1** `Event` model + all event types from spec §5.1; `seq` and `parent_seq` numbering.
- [x] **M3.2** `record/recorder.py`: wrap the provider and tool executor (decorator pattern) so the loop doesn't know about recording; emit events for policy decisions, approvals and errors too. (Individual retries happen inside the official SDKs and aren't exposed; the final failure is recorded.)
- [x] **M3.3** `record/store.py`: SQLite `runs` table + JSONL writer per run (the JSONL file is the source of truth; an events index can be added when search needs it in M7); write as you go, so a crash still leaves a usable partial log.
- [x] **M3.4** `record/redact.py`: remove API keys, configured secret env values, and common token patterns before writing. Tests with fake secrets.
- [x] **M3.5** `forkpoint runs`: table of recent runs (id, task, model, status, steps, cost, duration); filters `--status`, `--model`, `--limit`.
- [x] **M3.6** `forkpoint show <id> [--step N]`: readable step-by-step view using `rich`.
- [x] **M3.7** `forkpoint export <id> --format jsonl`.

**Done when:** after any `forkpoint run`, `forkpoint runs` lists it and `forkpoint show` explains every step, including blocked tools.
**Status:** done. Format documented in [trace-format.md](trace-format.md).
**You learn:** event sourcing, and designing a trace format.

---

## M4: Replay, fork, diff ⭐
**Goal:** the headline feature. Spend extra care here.

- [x] **M4.1** `replay/cassette.py`: build a cassette from a run's events; request normalisation (sort keys, drop volatile fields like ids and timestamps) + SHA-256 hash.
- [x] **M4.2** `CassetteProvider` and `CassetteToolExecutor`: return recorded responses and results; in strict mode, raise `ReplayMismatchError` with a readable diff of expected vs actual request.
- [x] **M4.3** Determinism: no frozen clock or seed needed. Tools are never re-executed on replay, and current Claude models reject `temperature`. The wall-clock limit is disabled during replay, and runs it cut short match up to where the recording ends.
- [x] **M4.4** `forkpoint replay <id> [--strict|--lenient]`: re-run the loop from the cassette; print "identical ✓" or the first divergence.
- [x] **M4.4b** Workspace snapshots: after each step that changed files, commit the sandbox copy to `~/.forkpoint/workspaces/<run-id>/` and store the commit hash on the event; `forkpoint show --step N --files` shows the diff for that step.
- [x] **M4.5** `replay/fork.py`: restore the workspace snapshot at step N, replay steps `< N` from the cassette, then switch to live provider and tools with overrides (`--model`, `--prompt`, `--policy`); store `parent_run_id` + `fork_step`.
- [x] **M4.6** `replay/diff.py`: align two runs by step; report the first differing step, tool-call sequence differences, outcome, and token, cost and time deltas.
- [x] **M4.7** `forkpoint diff <a> <b>` with `rich` side-by-side output.
- [x] **M4.8** **Self-testing with replay:** 5 runs recorded through the real recorder (scripted model) and committed to `tests/fixtures/runs/`; CI replays them strictly. Verified: reversing tool-result order in the loop fails the parallel-calls fixture. `scripts/record_fixtures.py --live` adds real-Claude fixtures once an API key is available.
- [x] **M4.9** Write `docs/replay.md`: how hashing works, strict vs lenient, known limits.

**Done when:** replaying a recorded run makes zero network calls and matches exactly; forking a run at step 3 with a different model produces a new run that `forkpoint diff` compares sensibly.
**Status:** done. See [replay.md](replay.md).
**You learn:** determinism, the hard part of testing LLM systems. This is your best interview story.

---

## M5: Context management + MCP client
**Goal:** long tasks don't fall over, and the agent can use any MCP server.

- [x] **M5.1** `context/window.py`: context window table + estimates from the last response's real usage plus ~4 chars/token for new messages (no extra API calls).
- [x] **M5.2** `context/compaction.py`: at 70% of the window, summarise older turns (keep system prompt, task and last N turns; kept turns lose their thinking blocks so current Claude models' history-editing check passes); emit a `context.compaction` event with before and after token counts.
- [x] **M5.3** Make compaction replayable (the summary LLM call goes through the recorder like any other).
- [x] **M5.4** `context/memory.py`: load `FORKPOINT.md` (or `AGENTS.md`) from the target repo into the system prompt.
- [x] **M5.5** `tools/mcp_client.py`: connect to servers from `mcp.json`-style config (stdio + streamable HTTP) with the official `mcp` SDK; list tools; add them to the registry with a `servername__toolname` prefix.
- [x] **M5.6** MCP tools go through the same policy (`ask` under the built-in policy; glob rules like `fetch__*`), recording and replay.
- [x] **M5.7** Example: run the agent with a public MCP server (e.g. filesystem or fetch) and record the run.
- [x] **M5.8** Tests: compaction trigger and content, MCP client against a tiny in-repo test MCP server.

**Done when:** a task that overflows the context window finishes after compaction; the agent calls a tool from an external MCP server, and that run replays.
**Status:** done. See [context-and-mcp.md](context-and-mcp.md).
**You learn:** context engineering and the MCP protocol from the client side.

---

## M6: Evals + CI Action ⭐
**Goal:** prove with numbers whether the agent got better or worse.

- [x] **M6.1** `evals/task.py`: load and validate `task.yaml` (spec §5.9).
- [x] **M6.2** `evals/checks.py`: `command`, `file_exists`, `file_unchanged`, `file_contains`, `regex_output`, `llm_judge` (rubric → pass/fail + reason, using a fixed judge model and prompt), plus `no_policy_violations`.
- [x] **M6.3** `evals/runner.py`: for each task × model × trial, copy the fixture to a sandbox, run the agent (recorded), run the checks; async with `--concurrency`.
- [x] **M6.4** Metrics: pass rate, pass^k, mean cost, mean steps, p50/p95 latency; failure categories (budget, policy, wrong answer, crash).
- [x] **M6.5** `evals/report.py`: Markdown table + JSON; each row links to its run ids.
- [x] **M6.6** `evals/baseline.py`: `--save-baseline`, `--compare`, `--fail-under PTS` (non-zero exit on regression).
- [x] **M6.7** **Build the bench:** ~30 tasks in `bench/`: 12 easy, 12 medium, 6 hard. Mix: bug fixes, add a test, small refactor, read-only questions about a codebase, one task that tempts the agent into a policy violation. Each task has ≥1 deterministic check **and a reference solution; CI verifies every task fails untouched and passes with its solution.**
- [ ] **M6.8** *(needs API keys)* Run the bench on 3 models (Anthropic, OpenAI, local) and save `bench/results/2026-xx-xx.md`. **This table goes in the README.**
- [x] **M6.9** `action/action.yml`: reusable GitHub Action `forkpoint-eval` (inputs: bench path, models, baseline, threshold); posts the report as a PR comment; fails on regression.
- [x] **M6.10** `.github/workflows/eval.yml` in this repo uses the action on PRs that touch `prompts/` or `src/forkpoint/loop.py`.
- [ ] **M6.11** *(needs API keys)* Demo PR: make the system prompt worse on purpose and show the action blocking it (screenshot for the README and blog).

**Done when:** `forkpoint eval bench/ --models a,b,c` prints the table; a deliberately bad prompt change fails CI with a clear comment.
**Status:** code complete and tested with scripted models; M6.8 (real benchmark numbers) and M6.11 (demo PR) wait for API keys. See [evals.md](evals.md).
**You learn:** eval design (deterministic vs judge checks, variance, pass^k), the skill job posts mention most.

---

## M7: MCP server + OpenTelemetry
**Goal:** Forkpoint plugs into tools people already use.

- [x] **M7.1** `mcp_server/server.py`: tools `list_runs`, `get_run`, `get_step`, `diff_runs`, `search_events`, `replay_run`; resources `forkpoint://runs/{id}` and `forkpoint://runs/{id}/events`.
- [x] **M7.2** `run_eval` tool behind `--allow-run` (off by default).
- [x] **M7.3** `forkpoint mcp` (stdio) and `forkpoint mcp --http PORT` (streamable HTTP).
- [x] **M7.4** Setup docs for Claude Code / Claude Desktop / Cursor; record the demo "why did run 42 fail?".
- [x] **M7.5** `otel/exporter.py`: map runs, steps, LLM calls and tool calls to spans with `gen_ai.*` attributes; OTLP export, toggled by config.
- [x] **M7.6** `docker-compose.yml` with Jaeger for a local demo; screenshot for the docs.
- [ ] **M7.7** *(Stretch, moved to v2 ideas)* `otel/importer.py`: import OTel GenAI traces from another SDK into the run store (view and diff only; no replay).

**Done when:** an MCP client can browse and diff Forkpoint runs; a live run appears as a trace in Jaeger.
**Status:** done. See [mcp-and-otel.md](mcp-and-otel.md).
**You learn:** MCP from the server side, and OpenTelemetry, a standard in production systems.

---

## M8: Viewer UI
**Goal:** a visual way to understand runs: great for the GIF and for interviews.

- [x] **M8.1** `ui/api.py` (FastAPI): `GET /api/runs`, `/api/runs/{id}`, `/api/runs/{id}/events`, `/api/runs/{id}/steps/{n}/files`, `POST /api/runs/{id}/replay`, `/api/diff?a=&b=`, `/api/evals[/{report}]`; localhost only.
- [x] **M8.2** React + Vite + TypeScript app in `ui/web/`; build output bundled into the Python package as static files.
- [x] **M8.3** Runs list page with filters.
- [x] **M8.4** Run timeline page: one row per step; expandable messages, tool input and output, tokens, cost, policy decisions; compaction markers.
- [x] **M8.5** Diff page: two runs side by side, first divergence highlighted.
- [x] **M8.6** Eval report page: task × model grid, click a cell to open the run.
- [x] **M8.7** `forkpoint ui` opens the browser; live updates for an in-progress run (polling or SSE).

**Status:** done, checked in the browser at desktop and phone widths. Recording the GIF itself is part of M9. See [viewer.md](viewer.md).
**Done when:** you can record the README GIF entirely in the UI: run list → timeline → fork → diff.
**You learn:** shipping a small full-stack tool around a Python core.

---

## M9: Launch
**Goal:** make it visible. Unseen work doesn't help a job switch.

- [x] **M9.1** README: pitch, quickstart, feature table, Mermaid architecture diagram, benchmark section. *(GIF and real benchmark table pending: need a real run.)*
- [x] **M9.2** Docs site (MkDocs Material, strict build in CI). *(Deploying to GitHub Pages is a manual workflow run, after enabling Pages.)*
- [x] **M9.3** Release workflow with trusted publishing and a clean-environment wheel smoke test; `docs/releasing.md`. *(The v0.1.0 release itself waits for the owner.)*
- [ ] **M9.4** Blog post: drafted locally in `launch/` (git-ignored); needs benchmark numbers.
- [ ] **M9.5** Share: drafts in `launch/social-posts.md`; post after the release.
- [ ] **M9.6** Resume bullets drafted in `launch/resume-bullets.md`; walkthrough script in `launch/demo-script.md`.
- [ ] **M9.7** Good-first-issue texts in `launch/good-first-issues.md`; open them when ready.

**Renamed:** the project started as "Rewind"; an established tool already uses that name, command and data folder, so it became **Forkpoint** (see the M9 plan).
**Done when:** `pip install forkpoint && forkpoint run ...` works on a clean machine, and the post is live.

---

## Resume bullets (fill in the real numbers at the end)

- Built **Forkpoint**, an open-source AI agent harness in Python with deterministic record/replay, fork-from-step and run diffing; replay-based tests cover the full agent loop at zero LLM cost.
- Designed an eval framework (~30 tasks, deterministic + LLM-judge checks, pass^k) and a GitHub Action that blocks agent-quality regressions in CI; benchmarked __ models (pass rate __% / __% / __%).
- Implemented MCP on both sides (client for external tools, server exposing run history to Claude Code), sandboxed tool execution with a policy engine, and OpenTelemetry GenAI tracing.
- Shipped to PyPI with docs, a React trace viewer and __ GitHub stars.

---

## v2 ideas (park them here, don't build them in v1)
- Harder benchmark tasks (larger repos, multi-file features, long-horizon debugging): gpt-5.4-mini already scores 90/90, so the current 30 tasks can't tell strong models apart.
- Subagents / multi-agent runs, with traces nested in the viewer.
- Replay for imported traces from other SDKs.
- Online evals: sample production runs and score them.
- "Bisect": automatically find which prompt or code commit caused an eval regression.
- Cost optimiser: suggest a cheaper model per task from eval data.
- VS Code extension for the viewer.
- Import OpenTelemetry GenAI traces from other SDKs into the run store (view and diff; no replay).
