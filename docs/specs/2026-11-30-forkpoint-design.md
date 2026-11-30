# Forkpoint: design spec

> A flight recorder for AI agents: an open-source agent harness where every run is recorded, can be replayed exactly, branched from any step, and checked in CI.

- **Status:** draft, 2026-11-30
- **Owner:** you
- **Task breakdown:** [../tasks.md](../tasks.md)

---

## 1. Why this exists

### The personal why
- **Career switch into AI engineering.** Job titles like *"AI Engineer, Harness & Eval"*, *"Agents & Harness"* and *"Agent Harness Engineer"* (NAVEX, Sparta, Manus, Resaro, Capgemini, PostFinance, late 2026) keep asking for the same four things: **the agent loop, MCP and tool integration, evals in CI, and tracing and guardrails.** Forkpoint covers all four in one repo you can point to.
- **Learning.** Build the internals yourself (no LangChain or framework wrapper) so you can explain every layer in an interview.

### The product why
Agent harnesses are crowded (deepagents ~31k stars, OpenHarness ~16k, OpenAI Agents SDK ~31k). What teams still lack is an answer to: **"Did my change to the prompt, tool or model make my agent worse, and at which step?"** Open-source record/replay and agent-eval tooling is thin (the closest repo found had 1 star). Forkpoint's headline is reliability; the harness is how you get there.

### What success looks like (end state)
1. `pip install forkpoint`, then `forkpoint run "fix the failing test" --repo ./demo` runs an agent and records it.
2. `forkpoint replay <run-id>` reproduces that run step by step, with **no LLM calls and no cost**.
3. `forkpoint fork <run-id> --at 7 --model gpt-x` re-runs from step 7 with a change, and `forkpoint diff` shows what changed.
4. `forkpoint eval bench/` runs a task suite across models and prints a results table (pass rate, cost, latency).
5. A GitHub Action fails a PR when agent pass rate drops below the baseline.
6. `forkpoint ui` opens a web timeline of any run.
7. Forkpoint runs as an **MCP server**, so Claude Code or any MCP client can search and inspect past runs.
8. The README has a demo GIF, a benchmark table across 3 models, and a link to a write-up blog post.

---

## 2. Goals, non-goals, anti-goals

**Goals**
- A small, readable agent harness (~3–5k lines of core code) built from first principles.
- Deterministic record and replay of agent runs.
- Fork from step N and diff two runs.
- An eval runner with real tasks, real checks and CI integration.
- MCP on both sides: Forkpoint is an MCP client (uses tools) and an MCP server (exposes runs).
- Guardrails: a permission policy, a sandbox, budgets, human approval.
- Model-agnostic: Anthropic, OpenAI and a local model (Ollama) behind one interface.
- OpenTelemetry-compatible traces, so runs can go to existing tools (Jaeger, Langfuse, etc.).

**Non-goals (v1)**
- Competing with Claude Code or Codex as a daily coding assistant.
- Multi-agent orchestration (subagents and teams). Possible v2.
- A hosted SaaS, accounts or multi-user auth.
- Fine-tuning or training.
- Supporting every LLM provider. Three is enough.

**Anti-goals (would count as failure even if it "works")**
- A thin wrapper around another framework, so you can't explain the internals.
- Replay that isn't actually deterministic ("mostly the same").
- Evals that only use an LLM judge, with no checks you wrote yourself.
- A huge, half-finished feature list. Five things done well beat fifteen at 60%.
- No numbers. The README must show real benchmark results.

---

## 3. Constraints

- **Time:** side project, about 6–8 weekends to v1 (one milestone ≈ one weekend).
- **Cost:** keep LLM spend small. Replay and cassettes make tests free; evals use small task counts and cheap models by default; Ollama works for offline development.
- **Language:** Python 3.12+ (most AI-engineering job descriptions ask for it). Viewer UI in TypeScript + React.
- **Licence:** MIT.
- **Runs on a laptop:** macOS and Linux. Docker is optional (needed only for the strict sandbox).

---

## 4. Approaches considered

| Approach | Upside | Downside | Verdict |
|---|---|---|---|
| **A. Build another general-purpose harness** | Shows harness skills | Crowded space, nothing to make it stand out, hard to get stars | ❌ |
| **B. Observability add-on only** (record and replay other people's agents, no harness of your own) | Useful, smaller | You never build the loop, MCP or guardrails, so half the job-description skills are missing | ❌ |
| **C. Own minimal harness, with record/replay/eval as the headline, plus adapters for other SDKs later** | Covers all four job skills, has a clear differentiator, useful beyond a demo | More scope, so milestones need discipline | ✅ **Chosen** |

Chosen because it covers the full stack hiring managers ask about, while the replay and eval story makes it different and shareable.

---

## 5. Architecture

```
                         ┌──────────────────────────────┐
  CLI (typer) ──────────▶│          Agent Loop          │◀── Policy (policy.yaml)
  Python API             │  plan → call LLM → tool → …  │◀── Budgets (steps/$/time)
  MCP server ───(reads)─▶│                              │
                         └──┬────────┬──────────┬───────┘
                            │        │          │
                 ┌──────────▼─┐ ┌────▼─────┐ ┌──▼──────────┐
                 │ Providers  │ │  Tools   │ │  Context    │
                 │ Anthropic  │ │ built-in │ │ budgeter,   │
                 │ OpenAI     │ │ MCP      │ │ compaction, │
                 │ Ollama     │ │ client   │ │ memory file │
                 └──────┬─────┘ └────┬─────┘ └─────────────┘
                        │            │
                 ┌──────▼────────────▼──────┐
                 │        Recorder          │  every LLM call + tool call
                 │  (event log + cassette)  │  becomes an Event
                 └──────┬───────────────────┘
                        │
           ┌────────────┼──────────────┬─────────────────┐
           ▼            ▼              ▼                 ▼
     SQLite + JSONL   Replayer /    OTel exporter     Eval runner
     (run store)      Forker/Diff   (OTLP)            (+ GitHub Action)
           │
           ▼
     Viewer UI (FastAPI + React)
```

### 5.1 Core concepts

- **Run:** one execution of the agent on one task. It has an id, config (model, prompt version, tools, policy), status and totals (tokens, cost, time).
- **Step:** one turn of the loop: an LLM call plus the tool calls it requested.
- **Event:** the atomic record. Types: `run.start`, `llm.request`, `llm.response`, `tool.call`, `tool.result`, `policy.decision`, `context.compaction`, `human.approval`, `error`, `run.end`. Each event has `run_id`, `step`, `seq`, `ts`, `type`, `payload`, `parent_seq`.
- **Cassette:** the subset of events needed to replay a run: LLM responses and tool results, keyed by `(step, seq, request_hash)`.

### 5.2 Agent loop
- Plain `while` loop: build messages → call the provider → if tool calls, check each against the policy → run it → append the results → repeat until the model ends its turn or a budget is hit.
- Async (`asyncio`). Independent tool calls in one step may run in parallel.
- Stop reasons: `completed`, `max_steps`, `max_cost`, `timeout`, `policy_denied`, `error`, `user_cancelled`.
- Streaming output to the CLI (nice to have in M1, required by M7 for the UI).

### 5.3 Providers
- One interface: `async def complete(messages, tools, config) -> ProviderResponse` with normalised tool calls, usage and stop reason.
- Implementations: Anthropic (default, `claude-opus-5-5`), OpenAI, Ollama (OpenAI-compatible endpoint).
- A pricing table for cost tracking per model, kept in one file.
- Retries on rate limits, 5xx and network errors come from the official SDKs (`max_retries`); Forkpoint maps the final failure to `ProviderError`. Recording each retry as an event is part of M3.

### 5.4 Tools
- A `@tool` decorator builds the JSON schema from type hints and the docstring (pydantic).
- Built-ins: `read_file`, `write_file`, `edit_file` (string replace), `list_dir`, `grep`, `run_shell`, `finish`.
- **MCP client:** connect to MCP servers from config (stdio and streamable HTTP) using the official `mcp` Python SDK. MCP tools show up in the same registry and go through the same policy.
- Tool output is truncated to a configurable size, with a note to the model saying it was cut.

### 5.5 Guardrails
- `policy.yaml`: per tool `allow | ask | deny`, path allow-globs for file tools, a shell command allowlist and denylist, network on or off.
- **Sandbox levels:**
  - `none`: runs in place (development only, prints a warning).
  - `workdir`: copies the target repo to a temporary working directory; file tools are confined to it.
  - `docker`: `run_shell` executes in a container with no network and the workdir mounted.
- **Budgets:** `max_steps`, `max_cost_usd`, `max_wall_seconds`, `max_tokens`.
- **Human approval:** tools marked `ask` pause and prompt in the CLI (in the UI later). The decision is recorded, and replay reuses it.
- Every policy decision is an event, so you can see why something was blocked.

### 5.6 Context management
- Token count per message (provider tokenizer if available, otherwise an estimate).
- When context passes **70%** of the model window, run **compaction**: summarise older turns into a single message, keep the system prompt, the task and the last N turns. Record it as a `context.compaction` event.
- An optional **memory file** (`FORKPOINT.md` in the target repo) is loaded into the system prompt, like CLAUDE.md or AGENTS.md.

### 5.7 Recorder and storage
- The recorder wraps the provider and tool executor (decorator pattern), so the loop doesn't know recording exists.
- Storage: **SQLite** (`~/.forkpoint/runs.db`) for run metadata and querying, plus **JSONL** per run (`~/.forkpoint/runs/<id>.jsonl`) for the full event stream. JSONL is easy to diff, attach to issues and commit as test fixtures.
- Secrets are redacted before writing (API keys, configured env var values, common token patterns).
- Export: `forkpoint export <id> --format otlp|jsonl`.

### 5.8 Replay, fork, diff (the headline)
- **Replay:** run the same loop with providers and tools swapped for cassette-backed fakes. Each request is hashed (normalised messages + tools + model params). On a hash match, return the recorded response. On a mismatch, fail loudly and show a diff of the request, because that means the code changed behaviour.
  - `--strict` (default): any mismatch is an error. This is how Forkpoint tests itself.
  - `--lenient`: match on `(step, seq)` only, warn on hash drift.
- **Workspace snapshots:** replaying the conversation is not enough for a coding agent; the files also have to be as they were. In `workdir`/`docker` sandboxes, the recorder makes a git commit inside the sandbox copy after every step that changed files, and stores the commit hash on that step's `tool.result` event. Snapshots live in `~/.forkpoint/workspaces/<run-id>/` (a bare git repo), so they survive after the temp dir is deleted.
- **Fork:** restore the workspace snapshot at step N, replay steps before N from the cassette, then switch to live providers and tools with a changed config (model, prompt, tool set, policy). The new run stores `parent_run_id` and `fork_step`. Forking a `sandbox: none` run is refused, because its file state can't be restored.
- **Diff:** compare two runs side by side: first step where they differ, tool-call sequence differences, final outcome, and token, cost and time deltas. CLI output plus the UI view.
- **Determinism notes:** record `temperature` and `seed`; mock time and random values inside tools during replay; tool results always come from the cassette, never re-executed.

### 5.9 Evals
- **Task format** (`bench/<task>/task.yaml`):
  ```yaml
  id: fix-off-by-one
  prompt: "The tests in tests/test_paginate.py fail. Fix the bug."
  fixture: ./repo            # copied into the sandbox per trial
  checks:
    - type: command          # deterministic
      run: pytest -q
      expect_exit: 0
    - type: file_unchanged
      path: tests/test_paginate.py
    - type: llm_judge        # optional, never the only check
      rubric: "Is the fix minimal and does it avoid special-casing the test input?"
  budget: { max_steps: 25, max_cost_usd: 0.50 }
  tags: [python, bugfix, easy]
  ```
- **Runner:** `forkpoint eval bench/ --models a,b,c --trials 3 --concurrency 4`. Every trial is a recorded run, so every eval failure can be replayed.
- **Metrics:** pass rate, pass^k (passes on all k trials), mean cost, mean steps, p50/p95 latency, failure categories (budget hit, policy denied, wrong answer, crash).
- **Baselines:** `forkpoint eval --save-baseline` writes `bench/baseline.json`; `forkpoint eval --compare baseline.json --fail-under 5` exits non-zero if pass rate drops more than 5 points.
- **Built-in bench (v1):** about 30 small tasks in fixture repos (Python bugs, small refactors, "add a test", reading-only questions), split easy/medium/hard. Every task has at least one deterministic check.
- **Reports:** Markdown table (for README and PR comments) and JSON.

### 5.10 MCP server
`forkpoint mcp` exposes, over stdio and streamable HTTP:
- tools: `list_runs(filter)`, `get_run(id)`, `get_step(id, n)`, `diff_runs(a, b)`, `search_events(query)`, `run_eval(task_id, model)` (behind a flag).
- resources: `forkpoint://runs/{id}` (summary) and `forkpoint://runs/{id}/events`.
- Demo for the README: ask Claude Code *"why did run 42 fail?"* and it inspects the run through Forkpoint's MCP server.

### 5.11 OpenTelemetry
- Map runs, steps, LLM calls and tool calls to spans using the **OTel GenAI semantic conventions** (`gen_ai.*` attributes).
- An optional OTLP exporter to send live runs to Jaeger, Langfuse, Phoenix, etc.
- Stretch: **import** OTel traces from other SDKs (Claude Agent SDK, OpenAI Agents SDK) into Forkpoint's run store, so the viewer and diff work for agents not built on Forkpoint.

### 5.12 Viewer UI
- `forkpoint ui` starts FastAPI on localhost and serves a React (Vite) single-page app.
- Pages: **Runs list** (filter by status, model, task, cost), **Run timeline** (steps as rows; expand to see messages, tool input and output, tokens, cost, policy decisions), **Diff view** (two runs side by side, first divergence highlighted), **Eval report** (task × model grid, click a cell to open the run).
- Read-only. No auth (binds to localhost only).

### 5.13 CLI surface (v1)
```
forkpoint run "<task>" [--repo PATH] [--model M] [--policy FILE] [--sandbox none|workdir|docker]
forkpoint runs [--status failed] [--limit 20]
forkpoint show <run-id> [--step N]
forkpoint replay <run-id> [--strict|--lenient]
forkpoint fork <run-id> --at N [--model M] [--prompt FILE] [--policy FILE]
forkpoint diff <run-a> <run-b>
forkpoint eval <bench-dir> [--models ...] [--trials K] [--compare FILE] [--fail-under PTS] [--save-baseline]
forkpoint export <run-id> --format jsonl|otlp
forkpoint mcp [--http PORT]
forkpoint ui [--port 7777]
```

---

## 6. Repo layout

```
forkpoint/
├── src/forkpoint/
│   ├── loop.py            # agent loop
│   ├── events.py          # Event / Run models (pydantic)
│   ├── providers/         # base.py, anthropic.py, openai.py, ollama.py, pricing.py
│   ├── tools/             # registry.py, builtin.py, mcp_client.py
│   ├── policy/            # policy.py, sandbox.py, budgets.py
│   ├── context/           # tokens.py, compaction.py, memory.py
│   ├── record/            # recorder.py, store.py (sqlite+jsonl), redact.py
│   ├── replay/            # cassette.py, replayer.py, fork.py, diff.py
│   ├── evals/             # task.py, checks.py, runner.py, report.py, baseline.py
│   ├── otel/              # exporter.py, importer.py
│   ├── mcp_server/        # server.py
│   ├── ui/                # api.py (FastAPI) + web/ (React app, built into static/)
│   └── cli.py             # typer entry point
├── bench/                 # built-in eval tasks + fixtures
├── tests/                 # unit + replay-based integration tests (no live LLM in CI)
├── examples/              # policy.yaml, mcp servers config, sample runs
├── .github/workflows/     # ci.yml (tests), eval.yml (agent regression check)
├── action/                # reusable GitHub Action: forkpoint-eval
└── docs/                  # spec, tasks, architecture notes, blog draft
```

---

## 7. Testing strategy
- **Unit tests** for every module (policy rules, hashing, compaction trigger, checks, diff).
- **Replay tests:** record a handful of real runs once, commit their JSONL as fixtures, and replay them in CI with `--strict`. This tests the whole loop at zero cost, and doubles as proof that replay works.
- **Fake provider** that returns scripted responses, for loop edge cases (budget hit, malformed tool call, tool exception).
- **Live tests** behind a `--live` marker, run manually or on a nightly workflow with a small budget.
- Tooling: `pytest`, `ruff`, `mypy --strict` on `src/`, `uv` for environments, pre-commit.

---

## 8. Decisions made, and what's left to the builder

**Decided**
- Python 3.12 + `uv`; `typer` CLI; `pydantic` v2 models; official `anthropic`, `openai` and `mcp` SDKs; SQLite + JSONL storage; FastAPI + React/Vite UI; MIT licence.
- Own agent loop, no agent framework.
- Default model: Anthropic `claude-opus-5-5` (override with `--model` or `default_model`); benchmark models: one Anthropic, one OpenAI, one local (Ollama).
- Replay is strict by default and is used to test Forkpoint itself.
- Every eval task has at least one deterministic check.

**Left to the builder (decide when you get there)**
- Exact compaction prompt and how many recent turns to keep.
- UI styling and component library (keep it plain: Tailwind is fine).
- Whether parallel tool calls ship in v1 or v1.1.
- Docker image choice for the sandbox.
- ~~Final package name on PyPI~~ Decided in M9: the project was renamed from "Rewind" to **Forkpoint** (PyPI `forkpoint`) because an established, similar project already uses the Rewind name, CLI command and data folder.

---

## 9. Risks

| Risk | Mitigation |
|---|---|
| Scope creep stalls the project | Strict milestone order; v1 = M0–M8 only; everything else goes to "v2 ideas" in tasks.md |
| Replay breaks on small request changes | Normalise requests before hashing (sort keys, strip volatile fields); lenient mode; clear mismatch diffs |
| LLM costs add up during evals | Cheap default models, small trial counts, Ollama for development, cassettes for tests |
| Provider APIs change | Thin provider layer, pinned SDK versions, replay fixtures catch breakage |
| Nobody sees it | M9 is entirely launch work: README, GIF, benchmark table, blog post, Show HN / r/LocalLLaMA / r/ClaudeAI posts |
