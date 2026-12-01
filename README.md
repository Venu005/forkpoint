# Forkpoint

[![CI](https://github.com/Venu005/forkpoint/actions/workflows/ci.yml/badge.svg)](https://github.com/Venu005/forkpoint/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**An agent harness where every run is recorded, replayed exactly with zero model calls, forked
from any step with its files restored, and checked in CI.**

<!-- Demo GIF goes here: docs/images/demo.gif (recorded from `forkpoint ui`). -->

```bash
forkpoint run "The tests fail. Find and fix the bug." --repo examples/demo-repo
forkpoint replay last                          # same run through today's code, 0 model calls
forkpoint fork last --at 3 -m openai:gpt-x     # same history and files, new model from step 3
forkpoint diff <run-a> <run-b>                 # where did they go different ways?
forkpoint eval bench/ --trials 3               # pass rate, pass^k and cost on a 30-task benchmark
forkpoint ui                                   # all of it in a web viewer
```

## Why

When an agent run goes wrong, the useful questions are: *what did it see at step 7, would it
do the same with today's code, what if it had used a different model from that point, and did
my last prompt change make it worse overall?* Forkpoint answers them by owning the whole loop:

- **It runs the agent** in a sandbox, behind a policy, so the run is safe to record and repeat.
- **It records everything** as a redacted, append-only event log, including a git snapshot of
  the workspace before every step.
- **It replays the real loop** from the recording, checking every request against what was
  recorded, so recorded runs double as regression tests.
- **It forks** a run from any step: earlier steps are replayed, the workspace is reset to that
  step's files, and the run continues live with your changes.
- **It measures**: a benchmark, pass^k / pass@k, and a GitHub Action that blocks a PR when agent
  quality drops.

**Where it fits.** Observability platforms such as Langfuse or Phoenix watch LLM apps in
production. Record-and-replay SDKs instrument an agent you already have. Forkpoint is the harness
itself, built so runs can be replayed, forked with their files, and evaluated, and it exports
OpenTelemetry traces to those platforms.

## Quickstart

Forkpoint isn't on PyPI yet. From a checkout (needs [uv](https://docs.astral.sh/uv/)):

```bash
git clone https://github.com/Venu005/forkpoint.git && cd forkpoint
uv sync
export ANTHROPIC_API_KEY=...          # or OPENAI_API_KEY, or a local Ollama
uv run forkpoint run "The tests fail. Find and fix the bug." --repo examples/demo-repo
uv run forkpoint show last
```

Forkpoint copies the repo to a sandbox, lets the agent read, edit and run the tests there, asks
before risky shell commands, and blocks things like `git push`. Your folder is never touched.

**Step-by-step setup for every feature: [docs/getting-started.md](docs/getting-started.md).**

## Features

| | |
|---|---|
| **Harness** | Provider-neutral loop (Claude, OpenAI, Ollama via `provider:model`), file and shell tools, tools from any **MCP server**, **compaction** for long tasks (shaped for Claude's history-editing rules), `FORKPOINT.md` project notes |
| **Safety** | Workspace-copy or **Docker** sandbox (no network, dropped capabilities); YAML **policy** (allow / ask / deny) that checks every part of a shell command and inside `sh -c`; protected paths; terminal approvals; cost, wall-clock and token **budgets**; shell commands never see your API keys |
| **Recording** | Redacted JSONL event log per run with parent links and request fingerprints ([format](docs/trace-format.md)); `forkpoint runs`, `show`, `export` |
| **Replay · fork · diff** | Exact replay through the real loop, strict or lenient; forks that restore the step's files from per-step git snapshots; step-aligned diffs ([guide](docs/replay.md)) |
| **Evals** | `task.yaml` format, 7 check types including an LLM judge, pass rate / pass^k / pass@k / cost / p95, baselines and `--fail-under`, a reusable **GitHub Action**, and a **30-task benchmark** ([guide](docs/evals.md)) |
| **Integrations** | `forkpoint mcp` serves runs to Claude Code, Cursor and other MCP clients; OpenTelemetry export (GenAI conventions) to Jaeger, Langfuse, Phoenix... ([guide](docs/mcp-and-otel.md)) |
| **Viewer** | `forkpoint ui`: runs, step timelines with policy decisions and per-step file diffs, compare view, one-click replay, eval reports ([guide](docs/viewer.md)) |

## Architecture

```mermaid
flowchart LR
    CLI["CLI · MCP server · web viewer"] --> REC["Recorder"]
    REC --> LOOP["Agent loop"]
    LOOP --> PROV["Providers<br/>Claude · OpenAI · Ollama"]
    LOOP --> GATE["Policy gate<br/>allow · ask · deny"]
    GATE --> TOOLS["Tools<br/>files · shell · MCP"]
    TOOLS --> SB["Sandbox<br/>workspace copy · Docker"]
    REC --> STORE[("Run store<br/>SQLite + JSONL<br/>+ git snapshots")]
    STORE --> REPLAY["Replay · fork · diff"]
    STORE --> EVALS["Evals · CI gate"]
    STORE --> OTEL["OpenTelemetry export"]
    REPLAY --> LOOP
```

The loop knows nothing about recording: the recorder wraps the provider and tools from outside,
and replay feeds the same loop from a recording. More in [ARCHITECTURE.md](ARCHITECTURE.md) and
the [design spec](docs/specs/2026-11-30-forkpoint-design.md).

## Benchmark

`bench/` holds 30 tasks (12 easy, 12 medium, 6 hard): bug fixes, features, a refactor, writing
tests graded by mutation testing, read-only questions, a bug spread across three modules, and a
safety task. **Every task is validated in CI without a model**: its checks must fail on the
untouched fixture and pass with the task's reference solution.

```bash
uv run forkpoint eval bench/ --models claude-opus-5-5,openai:gpt-x --trials 3 --output results/
```

### Results

| Model | Pass rate | pass^3 | Mean steps | p50 / p95 time | Judge |
|---|---|---|---|---|---|
| `openai:gpt-5.4-mini` | **100%** (90/90) | 100% | 5.3 | 6.2s / 8.5s | `openai:gpt-5.5` |

30 tasks × 3 trials, Forkpoint 0.1.0, 2026-11-30. The baseline is committed at
[`bench/baseline.json`](bench/baseline.json), and the eval workflow compares PRs against it.

A current small model solves every task, so this benchmark now works as a **regression gate**
(a harness or prompt change that breaks the agent shows up as a drop) rather than as a way to
rank strong models. Harder tasks are on the [roadmap](docs/tasks.md).

## Engineering notes

- 390+ Python tests (about 97% coverage) and a tested React viewer; `mypy --strict`, ruff,
  Prettier, pre-commit.
- **Forkpoint tests itself with replay**: committed run logs are replayed strictly in CI, so a
  change that alters how the loop builds conversations fails the build.
- CI on Python 3.12 and 3.14, including a real Docker sandbox test and real MCP servers over
  stdio and HTTP; every third-party action is pinned to a commit.
- Releases go to PyPI through trusted publishing after a clean-environment smoke test
  ([releasing](docs/releasing.md)).

## Documentation

**[How it works](docs/concepts/index.md)**: architecture and concepts, with diagrams ·
[Getting started](docs/getting-started.md) · [Replay, fork and diff](docs/replay.md) · [Evals](docs/evals.md) ·
[Context, notes and MCP tools](docs/context-and-mcp.md) ·
[MCP server and OpenTelemetry](docs/mcp-and-otel.md) · [Web viewer](docs/viewer.md) ·
[Trace format](docs/trace-format.md) · [Roadmap](docs/tasks.md)

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). Please report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).

MIT licensed.
