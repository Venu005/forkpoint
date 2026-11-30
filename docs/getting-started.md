# Getting started

From a fresh machine to every feature, step by step. Commands assume you're in the project
folder:

```bash
git clone https://github.com/Venu005/forkpoint.git
cd forkpoint
```

## 1. Prerequisites

| Tool | Needed for | Check |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | everything (Python environment, running commands) | `uv --version` |
| git | workspace snapshots, which forking needs | `git --version` |
| An API key | real agent runs (Anthropic, OpenAI, or a local Ollama) | — |
| Node 24 + npm | only to build the web viewer | `node --version` |
| Docker | optional: `--sandbox docker` and the Jaeger example | `docker info` |

## 2. Install and check it works

```bash
uv sync
uv run forkpoint --version
uv run pytest
```

You should see the version, then the test suite passing. No API key is needed for the tests.

**Optional: a global `forkpoint` command.** Then you can type `forkpoint …` anywhere instead of
`uv run forkpoint …`. Build the viewer first (step 7) if you want it included.

```bash
uv tool install .
```

## 3. Add an API key

Either export it in your shell:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

Or save it in `~/.forkpoint/config.toml`:

```toml
anthropic_api_key = "sk-ant-..."
default_model = "claude-opus-5-5"      # the default
# judge_model = "openai:<model>"       # grades llm_judge checks in evals (default: claude-opus-5-5)
# openai_api_key = "sk-..."
# ollama_host = "http://localhost:11434"
```

**Picking a model.** Every command takes `-m`:

- `claude-opus-5-5`: the default, the most capable, and the most expensive.
- `anthropic:claude-haiku-5-5`: very cheap, good for trying things out.
- `openai:<model-id>`: needs `OPENAI_API_KEY`.
- `ollama:llama3.2`: free and local. Run `ollama pull llama3.2` first, and pass
  `--context-window 8192` unless you've configured Ollama for a bigger window.

## 4. Your first run (no project, harmless tools)

```bash
uv run forkpoint run "What is 1234 * 5678? Use the calculator." -m anthropic:claude-haiku-5-5
```

You'll see the tool call (`→ calculator`), the result (`← 7006652`), the answer, and a summary
line with steps, tokens and cost. The run is recorded, and the last line shows its id.

## 5. A real coding task on the demo project

`examples/demo-repo` has an off-by-one bug and two failing tests:

```bash
uv run forkpoint run "The tests fail. Find and fix the bug." --repo examples/demo-repo
```

What happens:

- **Your folder is never touched.** The repo is copied to `~/.forkpoint/sandboxes/…` and the
  agent works there.
- **Some commands need your OK.** The agent can read, edit and run `pytest` without asking.
  Other shell commands show an approval prompt: answer `y`, `n`, or `a` ("always", for this
  exact command, for this run).
- **Some commands are always blocked,** like `git push`, `curl` and `sudo`, and the agent is
  told why.
- **At the end,** it prints where the changed copy is.

Useful options:

```bash
--max-cost 0.50 --max-time 300        # stop at $0.50 or 5 minutes
--sandbox docker                      # run commands in a container with no network
--policy examples/policy-mcp.yaml     # your own allow / ask / deny rules
--effort low                          # less thinking, cheaper (Claude only)
```

## 6. Look at what happened

```bash
uv run forkpoint runs                           # all runs: status, steps, tokens, cost
uv run forkpoint show last                      # step by step
uv run forkpoint show last --step 3             # one step in full
uv run forkpoint show last --step 3 --files     # the code changes made in that step
uv run forkpoint export last -o run.jsonl       # the raw event log
```

You can refer to a run by its full id, the start of the id, the last 6 characters, or `last`.

## 7. The web viewer

Build it once (and again after changing anything in `ui/web/`):

```bash
npm --prefix ui/web ci && npm --prefix ui/web run build
uv run forkpoint ui
```

It opens `http://127.0.0.1:7777`: the runs list, each run's timeline (with **Files** per step
and a **Replay** button), Compare (tick two runs on the Runs page), and Evals. More in the
[viewer guide](viewer.md).

## 8. Replay, fork, compare

```bash
uv run forkpoint replay last
```

Re-runs the recording through the current code with zero model calls, and tells you whether
it's identical.

```bash
uv run forkpoint fork last --at 3 -m anthropic:claude-haiku-5-5
```

Keeps steps 1–2, restores the files as they were before step 3, and continues live with Haiku.
It also accepts `--prompt new_prompt.md`, `--policy file.yaml` and `--max-steps N`.

```bash
uv run forkpoint diff <parent-id> <fork-id>
```

Shows where the two runs went different ways; the fork command prints this command for you.
More in the [replay guide](replay.md).

## 9. Evals and the benchmark

Start with the cheap smoke run (5 easy tasks):

```bash
uv run forkpoint eval bench/ --tag smoke -m anthropic:claude-haiku-5-5
```

Then the full benchmark (30 tasks, 3 trials each, two models):

```bash
uv run forkpoint eval bench/ --models claude-opus-5-5,anthropic:claude-haiku-5-5 --trials 3 --output results/
```

Save a baseline, then compare future runs against it:

```bash
uv run forkpoint eval bench/ --trials 3 --save-baseline bench/baseline.json
uv run forkpoint eval bench/ --trials 3 --compare bench/baseline.json --fail-under 5
```

The second command exits with code 1 if any model's pass rate drops more than 5 points.
Reports also appear on the viewer's Evals page.

!!! warning "Cost"
    The full benchmark on Opus is 90+ agent runs. Try Haiku or `--tag smoke` first.

More in the [evals guide](evals.md).

## 10. Use it on your own project

```bash
uv run forkpoint run "Add input validation to the signup form and a test for it" --repo /path/to/your/project
```

Add a `FORKPOINT.md` (or `AGENTS.md`) at your project's root with standing instructions, such
as how to run the tests or code style rules. It's added to every run's prompt.

## 11. MCP: extra tools, and access from Claude Code

**Give the agent tools from an MCP server.** The example uses the official fetch server, which
needs `uvx`:

```bash
uv run forkpoint run "Summarize https://example.com" --mcp-config examples/mcp.json --policy examples/policy-mcp.yaml
```

**Let Claude Code browse your runs** (list, show, diff, search, replay):

```bash
claude mcp add forkpoint -- uv --directory /path/to/forkpoint run forkpoint mcp
```

Then ask Claude Code *"why did my last Forkpoint run fail?"*. More in the
[MCP guide](context-and-mcp.md) and the [MCP server guide](mcp-and-otel.md).

## 12. Traces in Jaeger (optional, needs Docker)

```bash
docker compose -f examples/otel/docker-compose.yml up -d
uv run forkpoint export last --format otlp --endpoint http://localhost:4318
```

Open `http://localhost:16686` and pick the service `forkpoint`. To export every run
automatically, set `FORKPOINT_OTEL_ENDPOINT=http://localhost:4318`.

## 13. Development workflow

```bash
uv run pre-commit install                      # lint, format and type-check on every commit
uv run pytest                                  # Python tests (no API key needed)
uv run ruff check . && uv run mypy
npm --prefix ui/web test                       # viewer tests
ANTHROPIC_API_KEY=... uv run pytest -m live    # real-model tests (cost a little)
uv run --only-group docs mkdocs serve          # this docs site at http://127.0.0.1:8000
```

See [CONTRIBUTING.md](https://github.com/Venu005/forkpoint/blob/main/CONTRIBUTING.md) for the
conventions.

## 14. Troubleshooting

| You see | Fix |
|---|---|
| `No Anthropic credentials found` | Set `ANTHROPIC_API_KEY` (step 3). |
| `the judge model 'claude-opus-5-5' can't be used` (from `forkpoint eval`) | Some benchmark tasks are graded by a judge model, Claude by default. Pass `--judge-model openai:<model>`, or set `judge_model` in `config.toml`. |
| `Can't tell which provider serves 'x'` | Add a prefix: `openai:x` or `ollama:x`. |
| `Not run: … no one is available to approve it` | That command needed approval, but there was no terminal to answer in. Run in a normal terminal, or allow it in a `--policy` file. |
| The agent's commands say `python: command not found` or `No module named pytest` | The agent uses your shell's PATH, like any command you run. Activate your project's environment before running Forkpoint (for example `source .venv/bin/activate`), or add a `FORKPOINT.md` that says how to run the tests (for example ``Run the tests with `uv run pytest` ``). The demo repo's notes tell the agent to use `uvx pytest -q`. Evals don't need this: grading always uses Forkpoint's own Python. |
| `Could not start the Docker sandbox` | Start Docker, or use the default `--sandbox workdir`. |
| The viewer says it "hasn't been built" | Run the npm build in step 7. |
| `max_cost_usd is set but there is no price for …` | Add a price under `[pricing."openai:<model>"]` in `config.toml`, or drop `--max-cost`. |
| You want a clean slate | Everything Forkpoint stores is in `~/.forkpoint/` (runs, sandboxes, snapshots, eval reports). Delete that folder to start over. |

**Suggested first session:** steps 2 → 3 → 5 → 6 → 7 → 8 with Haiku. It costs a few cents and
shows every feature.
