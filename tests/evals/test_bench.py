"""Every benchmark task is solvable, and its checks really measure something.

For each task in bench/, without any model:
1. the checks FAIL on the untouched fixture (so a do-nothing agent can't pass), and
2. the checks PASS once the task's reference solution is applied.
llm_judge checks are answered "pass" here, so the deterministic checks alone must catch
the broken state.
"""

import shutil
from pathlib import Path

import pytest

from forkpoint.evals.checks import CheckContext, LLMJudge, run_checks
from forkpoint.evals.task import EvalTask, LLMJudgeCheck, load_suite
from forkpoint.providers.fake import FakeProvider, text_response
from forkpoint.sandbox.shell import LocalShell, python_shim_dir

BENCH = Path(__file__).parents[2] / "bench"
TASKS = load_suite(BENCH)


def always_pass_judge() -> LLMJudge:
    return LLMJudge(FakeProvider([text_response('{"pass": true, "reason": "ok"}')] * 5), "judge")


async def check(task: EvalTask, workspace: Path, answer: str) -> list[tuple[str, bool, str]]:
    ctx = CheckContext(
        workspace=workspace,
        fixture=task.fixture_path,
        task_prompt=task.prompt,
        final_text=answer,
        shell=LocalShell(workspace, extra_path=[python_shim_dir()]),  # as the eval runner does
        judge=always_pass_judge(),
    )
    return [(r.kind, r.passed, r.detail) for r in await run_checks(task.checks, ctx)]


def test_bench_shape() -> None:
    by_difficulty = {d: sum(t.difficulty == d for t in TASKS) for d in ("easy", "medium", "hard")}
    assert by_difficulty == {"easy": 12, "medium": 12, "hard": 6}
    assert sum("smoke" in t.tags for t in TASKS) == 5
    assert any(isinstance(c, LLMJudgeCheck) for t in TASKS for c in t.checks)
    for task in TASKS:
        assert (task.directory / "solution").is_dir(), f"{task.id} has no reference solution"


@pytest.mark.parametrize("task", TASKS, ids=[t.id for t in TASKS])
async def test_task_fails_untouched_and_passes_with_solution(
    task: EvalTask, tmp_path: Path
) -> None:
    assert task.fixture_path is not None
    untouched = tmp_path / "untouched"
    shutil.copytree(task.fixture_path, untouched)
    before = await check(task, untouched, answer="")
    assert not all(passed for _, passed, _ in before), f"{task.id}: checks pass without any work"

    solved = tmp_path / "solved"
    shutil.copytree(task.fixture_path, solved)
    solution = task.directory / "solution"
    answer = "Done."
    for path in solution.rglob("*"):
        if path.is_dir():
            continue
        relative = path.relative_to(solution)
        if relative.as_posix() == "ANSWER.md":
            answer = path.read_text()
            continue
        (solved / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, solved / relative)
    after = await check(task, solved, answer=answer)
    failures = [f"{kind}: {detail}" for kind, passed, detail in after if not passed]
    assert not failures, f"{task.id}: reference solution fails: {failures}"
