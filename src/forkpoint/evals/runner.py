"""Running a suite: every task x model x trial in its own sandbox, recorded and checked."""

from __future__ import annotations

import asyncio
import contextlib
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from forkpoint.config import DEFAULT_JUDGE_MODEL
from forkpoint.context.memory import with_project_notes
from forkpoint.errors import ForkpointError, ProviderError
from forkpoint.evals.checks import CheckContext, LLMJudge, run_checks
from forkpoint.evals.report import CheckOutcome, EvalReport, TaskInfo, TrialResult, categorize
from forkpoint.evals.task import LLMJudgeCheck
from forkpoint.loop import RunConfig, run_agent
from forkpoint.models import Usage
from forkpoint.policy import GuardedTools, Policy
from forkpoint.prompts import load_prompt
from forkpoint.providers import parse_model
from forkpoint.providers.pricing import cost_usd
from forkpoint.record.recorder import run_recorded
from forkpoint.sandbox.shell import DEFAULT_IMAGE, DockerShell, LocalShell, python_shim_dir
from forkpoint.sandbox.workspace import Workspace, prepare_workspace
from forkpoint.tools import ToolRegistry
from forkpoint.tools.workspace import workspace_tools

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from forkpoint.evals.task import EvalTask
    from forkpoint.providers.base import Provider
    from forkpoint.providers.pricing import ModelPrice
    from forkpoint.record.redact import Redactor
    from forkpoint.record.store import RunStore
    from forkpoint.sandbox.shell import ShellRunner


class JudgeUnavailableError(ForkpointError):
    """The suite has llm_judge checks, but the judge model can't be used."""


def eval_policy() -> Policy:
    """The built-in policy, but shell commands run without asking (nobody is there to ask).

    The deny list still applies, and every trial works on a throwaway copy.
    """
    builtin = Policy.builtin()
    return builtin.model_copy(update={"tools": {**builtin.tools, "run_shell": "allow"}})


@dataclass(frozen=True)
class EvalOptions:
    """How to run a suite."""

    models: Sequence[str]
    trials: int = 1
    concurrency: int = 4
    sandbox: str = "workdir"
    docker_image: str = DEFAULT_IMAGE
    judge_model: str | None = DEFAULT_JUDGE_MODEL


@dataclass
class _Deps:
    providers: dict[str, Provider]
    judge: LLMJudge | None
    judge_model: str | None
    store: RunStore | None
    redactor: Redactor | None
    sandboxes: Path
    pricing: Mapping[str, ModelPrice] | None
    options: EvalOptions


async def run_suite(
    tasks: Sequence[EvalTask],
    options: EvalOptions,
    *,
    provider_factory: Callable[[str], Provider],
    sandboxes: Path,
    store: RunStore | None = None,
    redactor: Redactor | None = None,
    pricing: Mapping[str, ModelPrice] | None = None,
    suite_name: str = "bench",
    on_trial: Callable[[TrialResult], None] | None = None,
) -> EvalReport:
    """Run every task on every model ``options.trials`` times and return the report.

    With a ``store`` every trial is recorded, so failures can be inspected and replayed.
    """
    needs_judge = any(isinstance(c, LLMJudgeCheck) for t in tasks for c in t.checks)
    judge = None
    if needs_judge and options.judge_model:
        judge = LLMJudge(
            provider_factory(options.judge_model), parse_model(options.judge_model).model
        )
        try:
            await judge.check_ready()
        except ProviderError as exc:
            msg = (
                f"These tasks have llm_judge checks, and the judge model {options.judge_model!r} "
                f"can't be used: {exc}\nPick a judge you have access to with --judge-model "
                "(for example --judge-model openai:<model>), or set judge_model in config.toml."
            )
            raise JudgeUnavailableError(msg) from exc
    deps = _Deps(
        providers={model: provider_factory(model) for model in options.models},
        judge=judge,
        judge_model=options.judge_model,
        store=store,
        redactor=redactor,
        sandboxes=sandboxes,
        pricing=pricing,
        options=options,
    )
    semaphore = asyncio.Semaphore(max(1, options.concurrency))

    async def one(task: EvalTask, model: str, trial: int) -> TrialResult:
        async with semaphore:
            result = await _run_trial(task, model, trial, deps)
        if on_trial is not None:
            on_trial(result)
        return result

    jobs = [
        one(task, model, trial)
        for task in tasks
        for model in options.models
        for trial in range(1, options.trials + 1)
    ]
    results = await asyncio.gather(*jobs)
    return EvalReport(
        suite=suite_name,
        models=list(options.models),
        trials=options.trials,
        tasks=[TaskInfo(id=t.id, difficulty=t.difficulty, tags=t.tags) for t in tasks],
        results=sorted(results, key=lambda r: (r.task_id, r.model, r.trial)),
    )


def _workspace(task: EvalTask, deps: _Deps) -> Workspace:
    if task.fixture_path is not None:
        return prepare_workspace(task.fixture_path, "workdir", deps.sandboxes)
    deps.sandboxes.mkdir(parents=True, exist_ok=True)
    return Workspace(Path(tempfile.mkdtemp(prefix=f"{task.id}-", dir=deps.sandboxes)), is_copy=True)


async def _run_trial(task: EvalTask, model: str, trial: int, deps: _Deps) -> TrialResult:
    started = time.monotonic()

    def failed(error: str, stop: str = "crashed") -> TrialResult:
        return TrialResult(
            task_id=task.id, difficulty=task.difficulty, model=model, trial=trial, passed=False,
            stop_reason=stop, duration_s=time.monotonic() - started, failure="crash", error=error,
        )  # fmt: skip

    try:
        workspace = await asyncio.to_thread(_workspace, task, deps)
        policy = Policy.load(task.policy_path) if task.policy_path else eval_policy()
        system = with_project_notes(task.system or load_prompt("coding_v1"), workspace.root)
        config = RunConfig(
            model=model,
            max_steps=task.budget.max_steps,
            max_cost_usd=task.budget.max_cost_usd,
            max_wall_seconds=task.budget.max_time_seconds,
            system=system,
        )
        # Benchmark tasks are self-contained, so the agent and the grader both use
        # Forkpoint's own Python (with pytest): results don't depend on the user's PATH.
        python_first = [python_shim_dir()]
        async with contextlib.AsyncExitStack() as stack:
            shell: ShellRunner
            if deps.options.sandbox == "docker":
                shell = await stack.enter_async_context(
                    DockerShell(workspace.root, image=deps.options.docker_image)
                )
            else:
                shell = LocalShell(workspace.root, extra_path=python_first)
            gate = GuardedTools(ToolRegistry(workspace_tools(workspace, shell)), policy, None)
            provider = deps.providers[model]
            run_id: str | None = None
            if deps.store is not None and deps.redactor is not None:
                run_id, result = await run_recorded(
                    task.prompt,
                    config,
                    provider,
                    gate,
                    store=deps.store,
                    redactor=deps.redactor,
                    gate=gate,
                    policy=policy,
                    pricing=deps.pricing,
                    repo=str(task.fixture_path or ""),
                    sandbox=deps.options.sandbox,
                    workspace=str(workspace.root),
                    snapshot_root=workspace.root,
                )
            else:
                result = await run_agent(task.prompt, config, provider, gate, pricing=deps.pricing)
            ctx = CheckContext(
                workspace=workspace.root,
                fixture=task.fixture_path,
                task_prompt=task.prompt,
                final_text=result.final_text,
                # Grade on the host even in Docker mode: the image may not have pytest.
                shell=LocalShell(workspace.root, extra_path=python_first),
                gate_records=gate.records,
                judge=deps.judge,
            )
            outcomes = await run_checks(task.checks, ctx)
    except Exception as exc:  # one broken trial must not stop the suite
        return failed(f"{type(exc).__name__}: {exc}")

    passed = all(o.passed for o in outcomes)
    return TrialResult(
        task_id=task.id,
        difficulty=task.difficulty,
        model=model,
        trial=trial,
        passed=passed,
        run_id=run_id,
        stop_reason=result.stop_reason.value,
        steps=result.steps,
        tokens=result.usage.total_tokens + ctx.judge_usage.total_tokens,
        cost_usd=_total_cost(result.cost_usd, ctx.judge_usage, deps),
        duration_s=time.monotonic() - started,
        checks=[
            CheckOutcome(kind=o.kind, passed=o.passed, detail=o.detail, errored=o.errored)
            for o in outcomes
        ],
        failure=categorize(
            passed,
            result.stop_reason.value,
            check_errored=all(o.errored for o in outcomes if not o.passed),
        ),
        error=result.error,
    )


def _total_cost(agent_cost: float | None, judge_usage: Usage, deps: _Deps) -> float | None:
    if agent_cost is None:
        return None
    if judge_usage == Usage() or deps.judge_model is None:
        return agent_cost
    judge_cost = cost_usd(judge_usage, parse_model(deps.judge_model).qualified, deps.pricing)
    return None if judge_cost is None else agent_cost + judge_cost
