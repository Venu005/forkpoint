"""Baselines: save a report's pass rates, then fail CI when a change makes them worse."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field, ValidationError

from forkpoint.errors import ConfigError

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from forkpoint.evals.report import EvalReport


class BaselineModel(BaseModel):
    """One model's saved results."""

    pass_rate: float
    tasks: dict[str, float]


class Baseline(BaseModel):
    """Saved pass rates to compare future runs against."""

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    suite: str
    trials: int
    models: dict[str, BaselineModel]

    def save(self, path: Path) -> None:
        """Write as pretty JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Baseline:
        """Read a baseline file.

        Raises:
            ConfigError: Missing or invalid file.
        """
        try:
            return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            raise ConfigError(f"cannot use baseline {path}: {exc}") from exc


def make_baseline(report: EvalReport) -> Baseline:
    """A baseline from ``report``."""
    return Baseline(
        suite=report.suite,
        trials=report.trials,
        models={
            model: BaselineModel(
                pass_rate=report.summary(model).pass_rate,
                tasks=report.task_pass_fraction(model),
            )
            for model in report.models
        },
    )


@dataclass(frozen=True)
class ModelDelta:
    """How one model moved against the baseline."""

    model: str
    before: float
    after: float
    regressed: bool

    @property
    def delta(self) -> float:
        """Change in percentage points."""
        return self.after - self.before


@dataclass(frozen=True)
class Comparison:
    """A report compared with a baseline."""

    fail_under: float
    models: list[ModelDelta]
    worse_tasks: list[tuple[str, str, float, float]] = field(default_factory=list)
    new_models: list[str] = field(default_factory=list)

    @property
    def regressed(self) -> bool:
        """Whether any shared model dropped more than ``fail_under`` points."""
        return any(m.regressed for m in self.models)

    def to_markdown(self) -> str:
        """A short Markdown section for PR comments."""
        lines = [
            "**Compared with baseline** "
            f"(fails if a model drops more than {self.fail_under:g} points)",
            "",
            "| Model | Baseline | Now | Δ | |",
            "|---|---:|---:|---:|---|",
        ]
        for m in self.models:
            mark = "❌ regression" if m.regressed else "✅"
            lines.append(
                f"| `{m.model}` | {m.before:.1f}% | {m.after:.1f}% | {m.delta:+.1f} | {mark} |"
            )
        for model in self.new_models:
            lines.append(f"| `{model}` | n/a | | | new, not gated |")
        if self.worse_tasks:
            lines += ["", "Tasks that got worse:"]
            lines += [
                f"- {task} (`{model}`): {before:.0%} → {after:.0%}"
                for model, task, before, after in self.worse_tasks
            ]
        return "\n".join(lines)


def _pass_rate_on(saved: BaselineModel, tasks: Iterable[str]) -> float:
    """The baseline's pass rate on ``tasks`` only, so a subset run is compared fairly."""
    shared = [saved.tasks[t] for t in tasks if t in saved.tasks]
    if not shared or len(shared) == len(saved.tasks):
        return saved.pass_rate
    return 100.0 * sum(shared) / len(shared)


def compare(report: EvalReport, baseline: Baseline, fail_under: float) -> Comparison:
    """Compare ``report`` with ``baseline``; only models present in both are gated."""
    deltas: list[ModelDelta] = []
    worse: list[tuple[str, str, float, float]] = []
    new_models: list[str] = []
    for model in report.models:
        saved = baseline.models.get(model)
        if saved is None:
            new_models.append(model)
            continue
        now = report.summary(model).pass_rate
        fractions = report.task_pass_fraction(model)
        rate_before = _pass_rate_on(saved, fractions.keys())
        deltas.append(ModelDelta(model, rate_before, now, now < rate_before - fail_under))
        for task, after in fractions.items():
            before = saved.tasks.get(task)
            if before is not None and after < before:
                worse.append((model, task, before, after))
    return Comparison(
        fail_under=fail_under, models=deltas, worse_tasks=worse, new_models=new_models
    )
