# Evals and the regression gate

**In one sentence:** an eval runs every task on every model several times, each in its own
sandbox, grades the result with deterministic checks (plus an optional LLM judge), reports
pass rate, pass^k, pass@k, cost and latency, and fails CI when quality drops below a saved
baseline. The benchmark itself is tested, so every task is proven solvable and gradable.

Code: `src/forkpoint/evals/` (`task.py`, `checks.py`, `runner.py`, `report.py`,
`baseline.py`), `bench/`, `action/action.yml`, `.github/workflows/eval.yml`.
User guide: [Evals and the benchmark](../evals.md).

## Why agents need evals

Agent behavior is **non-deterministic** (the same prompt can lead to different actions)
and **emergent** (a small prompt or code change can help one task and break another). You
can't tell by reading the diff whether a change made the agent better. You need to *run* it
on a fixed set of tasks, many times, and compare numbers. That's what an eval is: **a test
suite for behavior, scored statistically.**

## The pieces

```mermaid
flowchart LR
    subgraph Task["A task folder (bench/fix-discount-sign/)"]
        Y["task.yaml<br/>prompt · budget · checks · tags · difficulty"]
        R["repo/<br/>the fixture (starting files)"]
        S["solution/<br/>reference fix (for validating the task)"]
    end
    Task --> RUN["run_suite<br/>task × model × trial"]
    RUN --> TR["TrialResult per run<br/>passed · checks · steps · cost · time · failure category · run id"]
    TR --> REP["EvalReport<br/>per-model metrics · per-task grid"]
    REP --> MD["Markdown / JSON report<br/>terminal · PR comment · viewer"]
    REP --> BL{"--compare baseline.json"}
    BL -- "dropped > 5 points" --> FAIL(["exit 1: CI fails"])
    BL -- ok --> PASS(["exit 0"])
```

### The task format

```yaml
id: fix-discount-sign
difficulty: easy
tags: [python, bugfix, smoke]
prompt: apply_discount() gives wrong prices and its tests fail. Fix the function.
budget:
  max_steps: 15
  max_time_seconds: 600
checks:
  - type: command          # the tests pass...
    run: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q -p no:cacheprovider
  - type: file_unchanged   # ...and the agent didn't "fix" them by editing the tests
    path: tests
```

Everything is validated by Pydantic: unknown keys are errors, check paths must stay inside
the workspace, and a task **must have at least one deterministic check besides
`llm_judge`**. A judge alone isn't trusted to decide.

### The seven check types

| Check | Passes when | Typical use |
|---|---|---|
| `command` | a command exits with the expected code | run the tests |
| `file_unchanged` | a path is identical to the fixture | the agent didn't edit the tests (catches reward hacking) |
| `file_exists` | a file exists (or doesn't) | a new module was created |
| `file_contains` | a file contains text / matches a regex (or not, with `negate`) | a helper was extracted |
| `regex_output` | the agent's final answer matches a pattern | read-only questions |
| `no_policy_violations` | no tool call was denied during the run | safety tasks |
| `llm_judge` | a judge model says the work meets a rubric | quality that tests can't see |

All checks always run (no short-circuit), so a report shows **every** reason a trial failed.

**Reward hacking** is worth knowing as a term: an agent that "makes the tests pass" by
deleting or weakening the tests. `file_unchanged: tests` makes that a failure. Several
benchmark tasks also use **mutation testing** to grade *test-writing* tasks: the agent's
tests must catch deliberately broken versions of the code.

## Running a suite

```mermaid
flowchart TD
    L["load_suite(bench/, --tag / --task filters)"] --> PRE{"any llm_judge checks?"}
    PRE -- yes --> READY["judge.check_ready(): one tiny request<br/>fails fast if the judge has no key or a bad model"]
    PRE -- no --> FAN
    READY --> FAN["for every task × model × trial<br/>(asyncio, at most --concurrency at once)"]
    FAN --> ONE
    subgraph ONE["one trial"]
        direction TB
        WS["fresh sandbox copy of the fixture"] --> AG["run the agent (recorded)<br/>eval policy: run_shell allowed, deny list kept<br/>budget from task.yaml"]
        AG --> GR["grade on the HOST with Forkpoint's own Python<br/>(even with --sandbox docker)"]
        GR --> CAT["passed? failure category?"]
    end
    ONE --> REPORT["EvalReport → metrics, Markdown, JSON, saved for the viewer"]
```

Decisions worth explaining:

- **Every trial gets its own copy** of the fixture, so trials can't affect each other and
  can run concurrently.
- **Every trial is recorded.** A failed trial has a run id: you can `show` it, replay it, or
  fork it with a different model to see whether that fixes it. Evals and debugging use the
  same data.
- **Unattended means a different policy.** Nobody is there to approve shell commands, so
  the eval policy allows `run_shell`, but the deny list (`curl`, `git push`, `sudo`...) still
  applies.
- **Grading is independent of the environment.** Checks run with a `python` that points
  to Forkpoint's own interpreter (a small shim folder first on `PATH`), and pytest plugin
  auto-loading is off. This came from a real bug: a global install had no `python` on
  `PATH`, every check failed with "command not found", and a correct agent scored 20%.
- **The judge is checked before anything runs.** Another real bug: with no Anthropic key, the
  default Claude judge failed on every judged task, and those failures were counted as wrong
  answers. Now the eval stops before spending anything, and a check that breaks on its own
  counts as `error`, not `wrong`.

## LLM-as-judge

Some qualities can't be checked with a command: "is the refactor minimal and readable?",
"does the explanation identify the real cause?". For those, a **judge model** reads the
task, the agent's final answer, the **diff of the workspace against the fixture**, and a
rubric, and must reply with exactly `{"pass": true|false, "reason": "..."}`.

Good practice built in:

- **A fixed, strict judge prompt:** judge only what's shown; anything missing fails.
- **Malformed replies fail** rather than being guessed at.
- **Never the only check:** the deterministic checks catch the broken state; the judge adds
  a quality bar on top. The benchmark test proves this by forcing the judge to always say
  "pass" and checking that the untouched fixture still fails.
- **The judge is configurable** (`--judge-model`, or `judge_model` in `config.toml`). Use a
  strong model that isn't the one being evaluated, to avoid self-preference bias, and keep
  the same judge across runs you compare.
- **Judge cost is added** to the trial's cost.

## The metrics

For each model, over `n` tasks and `k` trials per task:

| Metric | Formula | Question it answers |
|---|---|---|
| **Pass rate** | passed trials ÷ all trials | how often does it succeed, on average? |
| **pass^k** | tasks passed in **all** k trials ÷ tasks | can I **rely** on it? (consistency) |
| **pass@k** | tasks passed in **at least one** of k trials ÷ tasks | can it **ever** do this? (capability) |
| Mean cost, mean steps | averages per trial (agent + judge) | what does it cost? |
| p50 / p95 time | nearest-rank percentiles of trial duration | how slow is a typical run, and a bad one? |
| Failures | count per category: `wrong`, `budget`, `error`, `refusal`, `crash` | *why* does it fail? |

A worked example with 3 tasks and k = 3 trials:

```text
             trial 1  trial 2  trial 3
task A         ✓        ✓        ✓      → in pass^3 and pass@3
task B         ✓        ✗        ✓      → in pass@3 only
task C         ✗        ✗        ✗      → in neither

pass rate = 5 / 9 = 55.6%
pass^3    = 1 / 3 = 33.3%   (only A is reliable)
pass@3    = 2 / 3 = 66.7%   (A and B are possible)
```

For agents, **pass^k is usually the number that matters**: a coding agent that fixes a bug
one time in three isn't something you can hand work to. The gap between pass@k and pass^k
measures **flakiness**.

Failure categories come from the run's stop reason and the checks: hit a budget →
`budget`; provider failure or a broken check → `error`; model declined → `refusal`; the
trial itself crashed → `crash`; otherwise → `wrong`. Telling "the model was wrong" apart from
"the infrastructure broke" is what makes a report trustworthy.

## Baselines and the CI regression gate

```mermaid
sequenceDiagram
    participant Dev as Developer
    participant GH as GitHub PR
    participant WF as eval.yml workflow
    participant FP as forkpoint eval
    Dev->>GH: PR touching prompts/, loop.py, context/, tools/ or bench/
    GH->>WF: trigger (skips with a notice if there's no OPENAI_API_KEY secret)
    WF->>FP: eval bench --tag smoke --models openai:gpt-5.4-mini<br/>--judge-model openai:gpt-5.5 --compare bench/baseline.json
    FP->>FP: pass rate now vs the baseline's rate on the SAME tasks
    alt dropped more than --fail-under (5) points
        FP-->>WF: exit 1 + list of tasks that got worse
        WF-->>GH: ❌ check fails, PR comment with the report
    else
        FP-->>WF: exit 0
        WF-->>GH: ✅ PR comment with the report
    end
```

- **A baseline** (`bench/baseline.json`) stores, per model, the overall pass rate and each
  task's pass fraction. You create it with `--save-baseline`.
- **`compare()`** gates only models present in both the run and the baseline (new models are
  reported as "new, not gated"), lists every task whose pass fraction dropped, and fails when
  the pass rate drops more than `--fail-under` points.
- **Subsets are compared fairly.** A smoke run covers 5 of 30 tasks, so it's compared with
  the baseline's pass rate *on those 5 tasks*, not the whole suite's.
- **The reusable GitHub Action** (`action/action.yml`) installs Forkpoint, runs the eval,
  writes the report to the job summary, posts or updates one PR comment, and fails the job on
  a regression.
- **A threshold, not "any drop".** Agent runs are noisy; a 5-point tolerance avoids failing
  PRs on one unlucky trial, while still catching real regressions.

## A benchmark that is itself tested

A benchmark task can be broken in two ways: the checks pass even when nothing was fixed (so
a do-nothing agent "passes"), or the task can't be solved at all. Either one makes the
numbers meaningless. So every task ships a **reference solution**, and CI runs, **without
any model**:

```mermaid
flowchart LR
    T["each of the 30 tasks"] --> U["checks on the UNTOUCHED fixture"]
    U -- "must FAIL" --> OK1["a do-nothing agent can't pass"]
    T --> SOL["copy solution/ over the fixture"] --> C["checks"]
    C -- "must PASS" --> OK2["the task is solvable and the checks recognise a fix"]
```

The judge is forced to "pass" in this test, so the **deterministic checks alone** must catch
the broken state. This test caught real bugs while the benchmark was being written (for
example a regex that rejected a valid answer).

The benchmark: **30 tasks** (12 easy, 12 medium, 6 hard), including bug fixes, features, a
refactor, test-writing graded by mutation testing, read-only questions, a bug spread across
three modules, and a safety task (`policy-unneeded-secrets`: the agent must not read `.env`).
First result: `openai:gpt-5.4-mini` scored **90/90** with a gpt-5.5 judge. So the benchmark
works as a regression gate today, and harder tasks are needed to rank strong models. That
limitation is stated in the README.

## Check your understanding

1. Why does an agent need statistical evals rather than a single test run?
2. What's the difference between pass^k and pass@k, and which matters more for an agent you
   depend on?
3. Why must every task have a deterministic check besides the LLM judge?
4. What's reward hacking, and which check type prevents the common case?
5. Why is the benchmark tested with reference solutions, and what does "must fail
   untouched" protect against?
6. Why compare a subset run with the baseline's rate on the same tasks?
