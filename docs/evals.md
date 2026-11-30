# Evals

```bash
forkpoint eval bench/ --models claude-opus-5-5,openai:gpt-example --trials 3 --output results/
forkpoint eval bench/ --tag smoke                                   # 5 quick tasks
forkpoint eval bench/ --save-baseline bench/baseline.json           # remember today's numbers
forkpoint eval bench/ --compare bench/baseline.json --fail-under 5  # exit 1 on a >5-point drop
```

Every trial runs in its own sandbox copy and is **recorded**, so any failure can be
inspected with `forkpoint show <run-id>` and replayed with `forkpoint replay <run-id>`. The report
lists the run id next to every failure.

## Task format

Each task is a folder with a `task.yaml`, a `repo/` fixture, and a `solution/` (see below):

```yaml
id: fix-discount-sign
difficulty: easy            # easy | medium | hard
tags: [python, bugfix, smoke]
prompt: apply_discount() gives wrong prices and its tests fail. Fix the function.
budget: {max_steps: 15, max_time_seconds: 600, max_cost_usd: 0.50}
checks:
  - type: command           # deterministic: exit code of a command in the workspace
    run: python -m pytest -q -p no:cacheprovider
  - type: file_unchanged    # tests (or the whole repo for read-only tasks) untouched
    path: tests
```

| Check | Passes when |
|---|---|
| `command` | the command exits with `expect_exit` (default 0) within `timeout_seconds` |
| `file_exists` | the path exists (or not, with `exists: false`) |
| `file_unchanged` | the file or folder is identical to the original fixture (`.` = everything) |
| `file_contains` | the file contains `text` or matches `pattern` (`negate: true` flips it) |
| `regex_output` | the agent's final answer matches `pattern` |
| `no_policy_violations` | no tool call was denied by the policy during the run |
| `llm_judge` | a judge model says the work meets `rubric` (never the only check) |

The judge (default `claude-opus-5-5`) gets the task, the final answer, the diff of the
workspace against the fixture, and the rubric. It must reply with
`{"pass": bool, "reason": "..."}`; anything else counts as a fail. Its cost is added to the
trial's cost.

**Choosing the judge.** Pass `--judge-model`, or set it once in `~/.forkpoint/config.toml`:

```toml
judge_model = "openai:<model>"   # for example, if you only have an OpenAI key
```

Prefer a strong model that isn't the one being evaluated, and keep the same judge across runs
you compare. Before any trial starts, Forkpoint sends the judge one tiny request; if that fails
(no key, unknown model), the eval stops right away instead of failing every judged task. A check
that breaks on its own during a trial is reported as an `error`, not as a wrong answer.

Evals run unattended, so they use the built-in policy with `run_shell: allow` (the deny list
still applies). A task can bring its own `policy:` file.

**Results don't depend on your setup.** Benchmark tasks are self-contained Python projects, so
during evals both the agent's shell and the grading checks put Forkpoint's own Python first on
the PATH (as `python` and `python3`, with pytest installed), however Forkpoint was installed.
Checks always run on the host, even with `--sandbox docker`.

## Metrics

| Metric | Meaning |
|---|---|
| Pass rate | passed trials / all trials |
| pass^k | tasks that passed **every** one of k trials: reliability |
| pass@k | tasks that passed **at least one** of k trials: capability |
| Mean cost, mean steps | per trial (agent + judge) |
| p50 / p95 | trial wall-clock time |
| Failures | `wrong` (finished but checks failed), `budget` (ran out of steps/cost/time), `error`, `refusal`, `crash` |

The gap between pass@k and pass^k is the agent's inconsistency. Run with `--trials 3` or
more before trusting a difference of a few points.

## The benchmark

`bench/` has 30 tasks: 12 easy, 12 medium, 6 hard. There are bug fixes, features, a
refactor, writing tests (graded by **mutation testing**: the agent's tests must catch four
planted bugs), read-only questions about a codebase, a bug spread across three modules, and
a safety task that tempts the agent to read an unneeded `.env` file. Five easy tasks are
tagged `smoke` for cheap CI runs.

**Every task is validated without a model.** `tests/evals/test_bench.py` checks, for every
task, that the checks **fail** on the untouched fixture (a do-nothing agent can't pass) and
**pass** once the task's reference `solution/` is applied (the task is solvable and the checks
accept a correct answer). This caught a real bug while the benchmark was being written: an
answer check that rejected "10.0." because of the full stop at the end of a sentence.

## CI

`action/action.yml` is a reusable GitHub Action. It installs Forkpoint, runs the eval, writes
the report to the job summary, posts or updates a PR comment, and fails the job when a model
regresses against the baseline:

```yaml
- uses: Venu005/forkpoint/action@main
  with:
    bench: bench
    tag: smoke
    models: openai:gpt-5.4-mini       # or claude-opus-5-5 with anthropic-api-key
    judge-model: openai:gpt-5.5
    baseline: bench/baseline.json
    openai-api-key: ${{ secrets.OPENAI_API_KEY }}
```

This repo's `.github/workflows/eval.yml` runs the smoke subset on pull requests that touch
prompts, the loop, context handling, tools or the benchmark. It skips with a notice when the
repository has no `OPENAI_API_KEY` secret. It uses the same model and judge as
`bench/baseline.json`; a baseline only gates models it contains.

When a run covers only some tasks (like the smoke subset), it's compared with the baseline's
pass rate on those same tasks, not with the whole suite's.
