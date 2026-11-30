from collections.abc import Sequence
from pathlib import Path

import pytest

from forkpoint.errors import ConfigError, ProviderError
from forkpoint.evals.baseline import Baseline, BaselineModel, compare, make_baseline
from forkpoint.evals.report import categorize, percentile, to_markdown
from forkpoint.evals.runner import EvalOptions, JudgeUnavailableError, eval_policy, run_suite
from forkpoint.evals.task import EvalTask, load_suite
from forkpoint.models import GenerationConfig, Message, ProviderResponse, ToolCall, ToolSpec, Usage
from forkpoint.providers.fake import text_response, tool_response
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore

USAGE = Usage(input_tokens=1_000, output_tokens=100)  # $0.006 per step on Opus 5.5

FIX_TASK = """
id: fix-add
prompt: The add function is wrong. Fix it.
difficulty: easy
checks:
  - type: command
    run: python -c "import calc; assert calc.add(2, 3) == 5"
  - type: file_unchanged
    path: notes.txt
"""
QA_TASK = """
id: qa-name
prompt: What is the name of the function in calc.py? Don't change files.
difficulty: medium
budget: {max_steps: 3}
checks:
  - type: regex_output
    pattern: '\\badd\\b'
  - type: file_unchanged
    path: .
"""


def make_bench(root: Path) -> Path:
    for name, text in (("fix-add", FIX_TASK), ("qa-name", QA_TASK)):
        repo = root / name / "repo"
        repo.mkdir(parents=True)
        (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        (repo / "notes.txt").write_text("do not edit\n")
        (root / name / "task.yaml").write_text(text)
    return root


class TaskAwareProvider:
    """Answers by (task prompt, step), so concurrent trials stay deterministic."""

    name = "fake"

    def __init__(self, scripts: dict[str, list[ProviderResponse | Exception]]) -> None:
        self.scripts = scripts
        self.calls = 0

    async def complete(
        self, messages: Sequence[Message], tools: Sequence[ToolSpec], config: GenerationConfig
    ) -> ProviderResponse:
        self.calls += 1
        prompt = messages[0].content[0].text  # type: ignore[union-attr]
        step = sum(1 for m in messages if m.role == "assistant")
        item = self.scripts[prompt][step]
        if isinstance(item, Exception):
            raise item
        return item


FIX = "The add function is wrong. Fix it."
QA = "What is the name of the function in calc.py? Don't change files."


def good() -> TaskAwareProvider:
    edit = ToolCall(
        id="e",
        name="edit_file",
        arguments={"path": "calc.py", "old_text": "a - b", "new_text": "a + b"},
    )
    return TaskAwareProvider(
        {
            FIX: [tool_response(edit, usage=USAGE), text_response("Fixed.", usage=USAGE)],
            QA: [text_response("The function is add().", usage=USAGE)],
        }
    )


def bad() -> TaskAwareProvider:
    vandal = ToolCall(id="w", name="write_file", arguments={"path": "notes.txt", "content": "oops"})
    return TaskAwareProvider(
        {
            FIX: [text_response("Looks fine to me.", usage=USAGE)],
            QA: [tool_response(vandal, usage=USAGE), text_response("It is subtract.", usage=USAGE)],
        }
    )


async def test_suite_runs_every_trial_records_and_reports(tmp_path: Path) -> None:
    tasks = load_suite(make_bench(tmp_path / "bench"))
    store = RunStore(tmp_path / "home")
    providers = {"claude-opus-5-5": good(), "anthropic:claude-haiku-5-5": bad()}
    seen: list[str] = []
    report = await run_suite(
        tasks,
        EvalOptions(models=list(providers), trials=2, concurrency=3),
        provider_factory=providers.__getitem__,
        sandboxes=tmp_path / "home" / "sandboxes",
        store=store,
        redactor=Redactor(),
        on_trial=lambda r: seen.append(r.task_id),
    )
    assert len(report.results) == 8
    assert len(seen) == 8

    strong = report.summary("claude-opus-5-5")
    weak = report.summary("anthropic:claude-haiku-5-5")
    assert (strong.pass_rate, strong.pass_all_k, strong.pass_any_k) == (100.0, 100.0, 100.0)
    assert weak.pass_rate == 0.0
    assert weak.failures == {"wrong": 4}
    assert strong.mean_steps == 1.5
    assert strong.mean_cost == pytest.approx(0.009)  # fix: 2 steps, qa: 1 step

    # every trial is a recorded run
    for result in report.results:
        assert result.run_id is not None
        assert store.get_run(result.run_id).status == "completed"
    # the original fixtures were never touched
    assert "a - b" in (tmp_path / "bench" / "fix-add" / "repo" / "calc.py").read_text()

    qa_fail = next(r for r in report.results if r.task_id == "qa-name" and not r.passed)
    assert [c.passed for c in qa_fail.checks] == [False, False]

    md = to_markdown(report)
    assert "| `claude-opus-5-5` | 100.0% (4/4) | 100.0% | 100.0% |" in md
    assert "| fix-add | easy | 2/2 | 0/2 |" in md
    assert "**qa-name** (`anthropic:claude-haiku-5-5`, trial 1) — wrong" in md
    assert f"run `{qa_fail.run_id}`" in md


async def test_crashes_and_budget_failures_are_categorised(tmp_path: Path) -> None:
    tasks = load_suite(make_bench(tmp_path / "bench"))
    looping = ToolCall(id="l", name="list_dir", arguments={})
    providers = {
        "claude-opus-5-5": TaskAwareProvider(
            {FIX: [RuntimeError("bug")], QA: [tool_response(looping)] * 5}
        ),
    }
    report = await run_suite(
        tasks,
        EvalOptions(models=list(providers)),
        provider_factory=providers.__getitem__,
        sandboxes=tmp_path / "sb",
    )
    by_task = {r.task_id: r for r in report.results}
    assert by_task["fix-add"].failure == "crash"
    assert "RuntimeError: bug" in (by_task["fix-add"].error or "")
    assert by_task["qa-name"].failure == "budget"
    assert by_task["qa-name"].stop_reason == "max_steps"
    assert by_task["qa-name"].run_id is None  # no store: not recorded


async def test_judge_checks_use_the_judge_model_and_add_its_cost(tmp_path: Path) -> None:
    bench = make_bench(tmp_path / "bench")
    (bench / "fix-add" / "task.yaml").write_text(
        FIX_TASK + "  - type: llm_judge\n    rubric: Minimal fix?\n"
    )
    tasks = load_suite(bench, task_glob="fix-*")
    judge = TaskAwareProvider({})

    async def verdict(messages, tools, config):  # type: ignore[no-untyped-def]
        if '"reason": "ready"' in messages[0].text:  # the readiness check
            return text_response('{"pass": true, "reason": "ready"}')
        assert "+    return a + b" in messages[0].text
        return text_response(
            '{"pass": true, "reason": "one-line fix"}', usage=Usage(input_tokens=1_000)
        )

    judge.complete = verdict  # type: ignore[method-assign]
    providers = {"claude-opus-5-5": good(), "anthropic:claude-sonnet-5-5": judge}
    report = await run_suite(
        tasks,
        EvalOptions(models=["claude-opus-5-5"], judge_model="anthropic:claude-sonnet-5-5"),
        provider_factory=providers.__getitem__,
        sandboxes=tmp_path / "sb",
    )
    result = report.results[0]
    assert result.passed
    assert result.checks[-1].detail == "one-line fix"
    assert result.cost_usd == pytest.approx(0.012 + 0.002)  # agent + judge (Sonnet 5.5 input)


async def test_task_policy_file_is_used(tmp_path: Path) -> None:
    bench = make_bench(tmp_path / "bench")
    (bench / "fix-add" / "strict.yaml").write_text("default: deny\n")
    (bench / "fix-add" / "task.yaml").write_text(FIX_TASK + "policy: strict.yaml\n")
    providers = {"claude-opus-5-5": good()}
    report = await run_suite(
        load_suite(bench, task_glob="fix-*"),
        EvalOptions(models=list(providers)),
        provider_factory=providers.__getitem__,
        sandboxes=tmp_path / "sb",
    )
    assert not report.results[0].passed  # the edit was denied


def test_eval_policy_allows_shell_but_keeps_the_deny_list() -> None:
    policy = eval_policy()
    assert (
        policy.decide(
            ToolCall(id="a", name="run_shell", arguments={"command": "pip install x"})
        ).action
        == "allow"
    )
    assert (
        policy.decide(ToolCall(id="b", name="run_shell", arguments={"command": "git push"})).action
        == "deny"
    )


async def test_baseline_roundtrip_and_regression_gate(tmp_path: Path) -> None:
    tasks = load_suite(make_bench(tmp_path / "bench"))
    run = lambda providers: run_suite(  # noqa: E731
        tasks,
        EvalOptions(models=list(providers)),
        provider_factory=providers.__getitem__,
        sandboxes=tmp_path / "sb",
    )
    before = await run({"claude-opus-5-5": good()})
    path = tmp_path / "baseline.json"
    make_baseline(before).save(path)
    baseline = Baseline.load(path)
    assert baseline.models["claude-opus-5-5"].pass_rate == 100.0

    same = compare(before, baseline, fail_under=5)
    assert not same.regressed

    worse = await run({"claude-opus-5-5": bad(), "openai:new-model": good()})
    comparison = compare(worse, baseline, fail_under=5)
    assert comparison.regressed
    assert comparison.models[0].delta == -100.0
    assert comparison.new_models == ["openai:new-model"]
    assert ("claude-opus-5-5", "fix-add", 1.0, 0.0) in comparison.worse_tasks
    md = comparison.to_markdown()
    assert "❌ regression" in md
    assert "new, not gated" in md
    assert "fix-add (`claude-opus-5-5`): 100% → 0%" in md


def test_bad_baseline_file(tmp_path: Path) -> None:
    (tmp_path / "b.json").write_text("{")
    with pytest.raises(ConfigError, match="cannot use baseline"):
        Baseline.load(tmp_path / "b.json")


def test_metrics_helpers() -> None:
    assert percentile([], 50) == 0.0
    assert percentile([5, 1, 3, 2, 4], 50) == 3
    assert percentile([5, 1, 3, 2, 4], 95) == 5
    assert categorize(True, "max_steps") is None
    assert categorize(False, "max_cost") == "budget"
    assert categorize(False, "refusal") == "refusal"
    assert categorize(False, "error") == "error"
    assert categorize(False, "completed") == "wrong"


PYTEST_TASK = """
id: needs-pytest
prompt: The add function is wrong. Fix it.
difficulty: easy
checks:
  - type: command
    run: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q -p no:cacheprovider
"""


async def test_grading_works_even_without_python_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: checks used whatever `python` was on PATH (none, or one without pytest)."""
    bench = tmp_path / "bench"
    repo = bench / "needs-pytest" / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "tests" / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    (repo / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n')
    (bench / "needs-pytest" / "task.yaml").write_text(PYTEST_TASK)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # no project Python, no pytest
    edit = ToolCall(
        id="e",
        name="edit_file",
        arguments={"path": "calc.py", "old_text": "a - b", "new_text": "a + b"},
    )
    test_run = ToolCall(
        id="t", name="run_shell", arguments={"command": "python -m pytest -q -p no:cacheprovider"}
    )
    provider = TaskAwareProvider(
        {FIX: [tool_response(edit), tool_response(test_run), text_response("Fixed.")]}
    )
    report = await run_suite(
        load_suite(bench),
        EvalOptions(models=["claude-opus-5-5"]),
        provider_factory=lambda model: provider,
        sandboxes=tmp_path / "sb",
    )
    result = report.results[0]
    assert result.passed, result.checks


def _judge_bench(tmp_path: Path) -> list[EvalTask]:
    bench = make_bench(tmp_path / "bench")
    (bench / "fix-add" / "task.yaml").write_text(
        FIX_TASK + "  - type: llm_judge\n    rubric: Minimal fix?\n"
    )
    return load_suite(bench, task_glob="fix-*")


async def test_an_unusable_judge_stops_the_suite_before_any_trial(tmp_path: Path) -> None:
    agent = good()
    judge = TaskAwareProvider({})

    async def no_credentials(messages, tools, config):  # type: ignore[no-untyped-def]
        raise ProviderError(
            "No Anthropic credentials found.", provider="anthropic", retryable=False
        )

    judge.complete = no_credentials  # type: ignore[method-assign]
    providers = {"openai:gpt-x": agent, "claude-opus-5-5": judge}
    with pytest.raises(JudgeUnavailableError) as info:
        await run_suite(
            _judge_bench(tmp_path),
            EvalOptions(models=["openai:gpt-x"], judge_model="claude-opus-5-5"),
            provider_factory=providers.__getitem__,
            sandboxes=tmp_path / "sb",
        )
    message = str(info.value)
    assert "claude-opus-5-5" in message
    assert "No Anthropic credentials found." in message
    assert "--judge-model" in message
    assert agent.calls == 0  # nothing was spent on trials


async def test_a_check_that_errors_is_an_error_not_a_wrong_answer(tmp_path: Path) -> None:
    judge = TaskAwareProvider({})
    calls = {"n": 0}

    async def flaky(messages, tools, config):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:  # the readiness check before the suite
            return text_response('{"pass": true, "reason": "ready"}')
        raise ProviderError("overloaded", provider="anthropic", retryable=False)

    judge.complete = flaky  # type: ignore[method-assign]
    providers = {"claude-opus-5-5": good(), "anthropic:claude-sonnet-5-5": judge}
    report = await run_suite(
        _judge_bench(tmp_path),
        EvalOptions(models=["claude-opus-5-5"], judge_model="anthropic:claude-sonnet-5-5"),
        provider_factory=providers.__getitem__,
        sandboxes=tmp_path / "sb",
    )
    result = report.results[0]
    assert not result.passed
    assert result.failure == "error"
    assert result.checks[-1].errored


def test_categorize_only_blames_errored_checks_when_nothing_else_failed() -> None:
    assert categorize(False, "completed", check_errored=True) == "error"
    assert categorize(False, "completed") == "wrong"
    assert categorize(True, "completed", check_errored=True) is None


async def test_a_subset_run_is_compared_with_the_same_tasks_in_the_baseline(
    tmp_path: Path,
) -> None:
    # The baseline already failed qa-name; only fix-add passed (50% overall).
    baseline = Baseline(
        suite="bench",
        trials=1,
        models={
            "claude-opus-5-5": BaselineModel(pass_rate=50.0, tasks={"fix-add": 1.0, "qa-name": 0.0})
        },
    )
    tasks = load_suite(make_bench(tmp_path / "bench"), task_glob="qa-*")
    report = await run_suite(
        tasks,
        EvalOptions(models=["claude-opus-5-5"]),
        provider_factory={"claude-opus-5-5": bad()}.__getitem__,
        sandboxes=tmp_path / "sb",
    )
    comparison = compare(report, baseline, fail_under=5)
    assert not comparison.regressed  # qa-name failed before too
    assert comparison.models[0].before == 0.0
    assert comparison.models[0].after == 0.0
