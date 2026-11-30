"""Eval results: per-trial records, per-model metrics and the Markdown report."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FailureCategory = Literal["wrong", "budget", "error", "refusal", "crash"]
BUDGET_STOPS = frozenset({"max_steps", "max_cost", "max_time", "token_budget", "max_tokens"})


def categorize(
    passed: bool, stop_reason: str, *, check_errored: bool = False
) -> FailureCategory | None:
    """Why a trial failed: ran out of budget, errored, refused, or got it wrong.

    ``check_errored`` means every failing check broke on its own (for example the judge
    couldn't be reached), so the failure says nothing about the agent.
    """
    if passed:
        return None
    if stop_reason in BUDGET_STOPS:
        return "budget"
    if stop_reason == "refusal":
        return "refusal"
    if stop_reason in {"error", "crashed"} or check_errored:
        return "error"
    return "wrong"


class CheckOutcome(BaseModel):
    """One check's result inside a trial."""

    model_config = ConfigDict(frozen=True)

    kind: str
    passed: bool
    detail: str = ""
    errored: bool = False


class TrialResult(BaseModel):
    """One task, run once, on one model."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    difficulty: str
    model: str
    trial: int
    passed: bool
    run_id: str | None = None
    stop_reason: str
    steps: int = 0
    tokens: int = 0
    cost_usd: float | None = None
    duration_s: float = 0.0
    checks: list[CheckOutcome] = Field(default_factory=list)
    failure: FailureCategory | None = None
    error: str | None = None


class ModelSummary(BaseModel):
    """Metrics for one model across the suite."""

    model: str
    trials: int
    passed: int
    pass_rate: float  # percent of trials
    tasks: int
    pass_all_k: float  # percent of tasks that passed every trial (pass^k)
    pass_any_k: float  # percent of tasks that passed at least one trial (pass@k)
    mean_cost: float | None
    total_cost: float | None
    mean_steps: float
    p50_s: float
    p95_s: float
    failures: dict[str, int]


class TaskInfo(BaseModel):
    """A task as listed in a report."""

    id: str
    difficulty: str
    tags: list[str] = Field(default_factory=list)


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile (0 for an empty list)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


class EvalReport(BaseModel):
    """Everything an eval run produced."""

    suite: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    models: list[str]
    trials: int
    tasks: list[TaskInfo]
    results: list[TrialResult]

    def for_model(self, model: str) -> list[TrialResult]:
        """Trials of one model."""
        return [r for r in self.results if r.model == model]

    def summary(self, model: str) -> ModelSummary:
        """Metrics for ``model``."""
        trials = self.for_model(model)
        by_task: dict[str, list[bool]] = defaultdict(list)
        for trial in trials:
            by_task[trial.task_id].append(trial.passed)
        costs = [t.cost_usd for t in trials if t.cost_usd is not None]
        known_cost = len(costs) == len(trials) and trials
        failures: dict[str, int] = defaultdict(int)
        for trial in trials:
            if trial.failure:
                failures[trial.failure] += 1
        passed = sum(t.passed for t in trials)
        n_tasks = len(by_task) or 1
        return ModelSummary(
            model=model,
            trials=len(trials),
            passed=passed,
            pass_rate=100 * passed / len(trials) if trials else 0.0,
            tasks=len(by_task),
            pass_all_k=100 * sum(all(v) for v in by_task.values()) / n_tasks,
            pass_any_k=100 * sum(any(v) for v in by_task.values()) / n_tasks,
            mean_cost=sum(costs) / len(costs) if known_cost else None,
            total_cost=sum(costs) if known_cost else None,
            mean_steps=sum(t.steps for t in trials) / len(trials) if trials else 0.0,
            p50_s=percentile([t.duration_s for t in trials], 50),
            p95_s=percentile([t.duration_s for t in trials], 95),
            failures=dict(failures),
        )

    def task_pass_fraction(self, model: str) -> dict[str, float]:
        """Fraction of trials passed per task for ``model``."""
        by_task: dict[str, list[bool]] = defaultdict(list)
        for trial in self.for_model(model):
            by_task[trial.task_id].append(trial.passed)
        return {task: sum(v) / len(v) for task, v in by_task.items()}


def _money(value: float | None) -> str:
    return f"${value:.4f}" if value is not None else "n/a"


def to_markdown(report: EvalReport, *, extra: str = "") -> str:
    """The report as Markdown: summary table, per-task grid, failures with run ids."""
    k = report.trials
    lines = [
        f"## Forkpoint eval: {report.suite}",
        "",
        f"{len(report.tasks)} tasks x {k} trial{'s' if k != 1 else ''} x "
        f"{len(report.models)} model{'s' if len(report.models) != 1 else ''} · "
        f"{report.created_at:%Y-%m-%d %H:%M} UTC",
        "",
        f"| Model | Pass rate | pass^{k} | pass@{k} | Mean cost | Mean steps "
        "| p50 | p95 | Failures |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for model in report.models:
        s = report.summary(model)
        failures = (
            ", ".join(f"{name} {count}" for name, count in sorted(s.failures.items())) or "none"
        )
        lines.append(
            f"| `{model}` | {s.pass_rate:.1f}% ({s.passed}/{s.trials}) | {s.pass_all_k:.1f}% | "
            f"{s.pass_any_k:.1f}% | {_money(s.mean_cost)} | {s.mean_steps:.1f} | "
            f"{s.p50_s:.1f}s | {s.p95_s:.1f}s | {failures} |"
        )
    if extra:
        lines += ["", extra]

    lines += ["", "<details><summary>Per task</summary>", "",
              "| Task | Difficulty | " + " | ".join(f"`{m}`" for m in report.models) + " |",
              "|---|---|" + "---:|" * len(report.models)]  # fmt: skip
    fractions = {m: report.for_model(m) for m in report.models}
    for task in report.tasks:
        cells = []
        for model in report.models:
            trials = [t for t in fractions[model] if t.task_id == task.id]
            cells.append(f"{sum(t.passed for t in trials)}/{len(trials)}")
        lines.append(f"| {task.id} | {task.difficulty} | " + " | ".join(cells) + " |")
    lines += ["", "</details>"]

    failed = [r for r in report.results if not r.passed]
    if failed:
        lines += ["", "<details><summary>Failures</summary>", ""]
        for r in failed:
            first = next((c for c in r.checks if not c.passed), None)
            why = r.error or (f"{first.kind}: {first.detail}" if first else r.stop_reason)
            why = " ".join(why.split())[:200]
            run = f" · run `{r.run_id}`" if r.run_id else ""
            lines.append(
                f"- **{r.task_id}** (`{r.model}`, trial {r.trial}) — {r.failure}: {why}{run}"
            )
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"
