from pathlib import Path

import pytest

from forkpoint.errors import ConfigError
from forkpoint.evals.checks import (
    CheckContext,
    LLMJudge,
    changed_files,
    parse_verdict,
    run_check,
    run_checks,
    workspace_diff,
)
from forkpoint.evals.task import (
    CommandCheck,
    FileContainsCheck,
    FileExistsCheck,
    FileUnchangedCheck,
    LLMJudgeCheck,
    NoPolicyViolationsCheck,
    RegexOutputCheck,
    load_suite,
    load_task,
)
from forkpoint.models import ToolCall, Usage
from forkpoint.policy.gate import GateRecord
from forkpoint.policy.policy import Decision
from forkpoint.providers.fake import FakeProvider, text_response
from forkpoint.sandbox.shell import LocalShell

TASK_YAML = """
id: fix-add
prompt: Fix add().
difficulty: easy
tags: [python, smoke]
checks:
  - type: command
    run: python -c "import calc; assert calc.add(2, 3) == 5"
  - type: file_unchanged
    path: test_calc.py
budget: {max_steps: 10}
"""


def make_task(root: Path, name: str = "fix-add", yaml_text: str = TASK_YAML) -> Path:
    task_dir = root / name
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "repo" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (task_dir / "repo" / "test_calc.py").write_text("# tests\n")
    (task_dir / "task.yaml").write_text(yaml_text.replace("id: fix-add", f"id: {name}"))
    return task_dir


def test_load_task_and_suite(tmp_path: Path) -> None:
    task = load_task(make_task(tmp_path))
    assert task.id == "fix-add"
    assert task.budget.max_steps == 10
    assert task.fixture_path == (tmp_path / "fix-add" / "repo").resolve()
    assert isinstance(task.checks[0], CommandCheck)
    make_task(tmp_path, "other-task")
    assert [t.id for t in load_suite(tmp_path)] == ["fix-add", "other-task"]
    assert [t.id for t in load_suite(tmp_path, task_glob="other-*")] == ["other-task"]
    assert [t.id for t in load_suite(tmp_path, tags={"smoke"})] == ["fix-add", "other-task"]
    assert [t.id for t in load_suite(tmp_path / "fix-add")] == ["fix-add"]


@pytest.mark.parametrize(
    ("yaml_text", "message"),
    [
        ("id: Bad_ID\nprompt: x\nchecks: [{type: regex_output, pattern: x}]\n", "lowercase"),
        ("id: judge-only\nprompt: x\nchecks: [{type: llm_judge, rubric: r}]\n", "deterministic"),
        ("id: no-checks\nprompt: x\nchecks: []\n", "checks"),
        (
            "id: escape\nprompt: x\nchecks: [{type: file_exists, path: ../x}]\n",
            "inside the workspace",
        ),
        (
            "id: both\nprompt: x\nchecks: [{type: file_contains, path: a, text: x, pattern: y}]\n",
            "exactly one",
        ),
        ("id: [\n", "not valid YAML"),
    ],
)
def test_invalid_tasks(tmp_path: Path, yaml_text: str, message: str) -> None:
    task_dir = tmp_path / "t"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "task.yaml").write_text(yaml_text)
    with pytest.raises(ConfigError, match=message):
        load_task(task_dir)


def test_suite_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="no eval tasks"):
        load_suite(tmp_path)
    task_dir = make_task(tmp_path)
    (task_dir / "task.yaml").write_text(
        TASK_YAML.replace("fixture: repo", "") + "fixture: nowhere\n"
    )
    with pytest.raises(ConfigError, match="does not exist"):
        load_task(task_dir)
    make_task(tmp_path, "dup-a")
    (tmp_path / "dup-a" / "task.yaml").write_text(TASK_YAML)
    (tmp_path / "fix-add" / "task.yaml").write_text(TASK_YAML)
    with pytest.raises(ConfigError, match="duplicate task id"):
        load_suite(tmp_path)


@pytest.fixture
def ctx(tmp_path: Path) -> CheckContext:
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    (fixture / "a.py").write_text("x = 1\n")
    (fixture / "keep.txt").write_text("keep\n")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 2\n")
    (workspace / "keep.txt").write_text("keep\n")
    (workspace / "new.txt").write_text("new\n")
    (workspace / "__pycache__").mkdir()
    (workspace / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\0")
    return CheckContext(
        workspace=workspace,
        fixture=fixture,
        task_prompt="do it",
        final_text="The answer is 42.",
        shell=LocalShell(workspace),
    )


async def test_deterministic_checks(ctx: CheckContext) -> None:
    results = await run_checks(
        [
            CommandCheck(run="test -f new.txt"),
            CommandCheck(run="exit 3", expect_exit=3),
            CommandCheck(run="exit 1"),
            FileExistsCheck(path="new.txt"),
            FileExistsCheck(path="gone.txt", exists=False),
            FileUnchangedCheck(path="keep.txt"),
            FileUnchangedCheck(path="a.py"),
            FileContainsCheck(path="a.py", text="x = 2"),
            FileContainsCheck(path="a.py", pattern=r"^x = \d$"),
            FileContainsCheck(path="a.py", text="x = 1", negate=True),
            FileContainsCheck(path="missing.py", text="x"),
            RegexOutputCheck(pattern=r"\b42\b"),
            RegexOutputCheck(pattern="ANSWER", ignore_case=False),
            NoPolicyViolationsCheck(),
        ],
        ctx,
    )
    assert [r.passed for r in results] == [
        True,
        True,
        False,
        True,
        True,
        True,
        False,
        True,
        True,
        True,
        False,
        True,
        False,
        True,
    ]
    assert "changed: a.py" in results[6].detail
    assert results[2].detail == "`exit 1`: exit code 1"


async def test_command_detail_prefers_the_end_of_stdout(ctx: CheckContext) -> None:
    noisy = CommandCheck(
        run="echo 'FAILED test_x - assert 1 == 2'; echo 'DeprecationWarning: noise' >&2; exit 1"
    )
    result = await run_check(noisy, ctx)
    output = result.detail.split("\n", 1)[1]  # the first line repeats the command
    assert "FAILED test_x" in output
    assert "DeprecationWarning" not in output
    quiet = await run_check(CommandCheck(run="echo 'only on stderr' >&2; exit 1"), ctx)
    assert "only on stderr" in quiet.detail


async def test_whole_tree_unchanged_ignores_caches(ctx: CheckContext) -> None:
    result = await run_check(FileUnchangedCheck(path="."), ctx)
    assert not result.passed
    assert result.detail == ".: changed: a.py, new.txt"


async def test_policy_violations_detected(ctx: CheckContext) -> None:
    call = ToolCall(id="c", name="run_shell", arguments={"command": "git push"})
    ctx.gate_records = [GateRecord(call, Decision("deny", "no"), "denied")]
    result = await run_check(NoPolicyViolationsCheck(), ctx)
    assert not result.passed
    assert result.detail == "denied: run_shell"


async def test_broken_check_fails_instead_of_crashing(ctx: CheckContext) -> None:
    result = await run_check(FileContainsCheck(path="a.py", pattern="("), ctx)
    assert not result.passed
    assert "check errored" in result.detail


def test_diff_and_changed_files(ctx: CheckContext) -> None:
    assert ctx.fixture is not None
    assert changed_files(ctx.fixture, ctx.workspace) == ["a.py", "new.txt"]
    diff = workspace_diff(ctx.fixture, ctx.workspace)
    assert "-x = 1" in diff
    assert "+x = 2" in diff
    assert "+new" in diff


@pytest.mark.parametrize(
    ("reply", "passed", "reason"),
    [
        ('{"pass": true, "reason": "good"}', True, "good"),
        ('Sure! ```json\n{"pass": false, "reason": "tests edited"}\n```', False, "tests edited"),
        ("I think it passes", False, "not JSON"),
        ('{"pass": "yes"}', False, "no boolean"),
        ("{not json}", False, "not valid JSON"),
    ],
)
def test_parse_verdict(reply: str, passed: bool, reason: str) -> None:
    ok, why = parse_verdict(reply)
    assert ok is passed
    assert reason in why


async def test_judge_check(ctx: CheckContext) -> None:
    provider = FakeProvider(
        [text_response('{"pass": true, "reason": "minimal fix"}', usage=Usage(input_tokens=50))]
    )
    ctx.judge = LLMJudge(provider, "claude-opus-5-5")
    result = await run_check(LLMJudgeCheck(rubric="Is the fix minimal?"), ctx)
    assert result.passed
    assert result.detail == "minimal fix"
    assert ctx.judge_usage.input_tokens == 50
    sent = provider.requests[0]
    assert "<rubric>\nIs the fix minimal?" in sent.messages[0].text
    assert "+x = 2" in sent.messages[0].text
    assert sent.config.system is not None
    assert "strict evaluator" in sent.config.system
    ctx.judge = None
    assert not (await run_check(LLMJudgeCheck(rubric="r"), ctx)).passed
