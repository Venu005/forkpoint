"""Running a task's checks against a finished trial."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from forkpoint.evals.task import (
    CommandCheck,
    FileContainsCheck,
    FileExistsCheck,
    FileUnchangedCheck,
    LLMJudgeCheck,
    NoPolicyViolationsCheck,
    RegexOutputCheck,
)
from forkpoint.models import GenerationConfig, Message, Usage
from forkpoint.sandbox.workspace import COPY_IGNORE

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from forkpoint.evals.task import Check
    from forkpoint.policy.gate import GateRecord
    from forkpoint.providers.base import Provider
    from forkpoint.sandbox.shell import ShellRunner

_DETAIL_CHARS = 600
_DIFF_CHARS = 30_000
_SKIP = frozenset({*COPY_IGNORE, ".git", ".forkpoint"})

JUDGE_SYSTEM = (
    "You are a strict evaluator of an AI coding agent's work. You get the task, the agent's "
    "final answer, the changes it made to the project, and a rubric. Decide whether the work "
    "meets the rubric. Judge only what is shown; if something required isn't shown, it fails. "
    'Reply with only a JSON object: {"pass": true or false, "reason": "one or two sentences"}.'
)


@dataclass(frozen=True)
class CheckResult:
    """The outcome of one check."""

    kind: str
    passed: bool
    detail: str = ""
    errored: bool = False  # the check itself broke, so it says nothing about the agent


@dataclass(frozen=True)
class JudgeVerdict:
    """What the judge decided."""

    passed: bool
    reason: str
    usage: Usage = field(default_factory=Usage)


def parse_verdict(text: str) -> tuple[bool, str]:
    """Read ``{"pass": bool, "reason": str}`` from the judge's reply; anything else fails."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return False, f"judge reply was not JSON: {text[:200]!r}"
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return False, f"judge reply was not valid JSON: {text[:200]!r}"
    if not isinstance(data, dict) or not isinstance(data.get("pass"), bool):
        return False, f"judge reply had no boolean 'pass': {text[:200]!r}"
    return data["pass"], str(data.get("reason", ""))


class LLMJudge:
    """Grades work against a rubric with a fixed prompt."""

    def __init__(self, provider: Provider, model: str, *, max_tokens: int = 2_000) -> None:
        """Use ``provider`` with the bare model id ``model``."""
        self.provider = provider
        self.config = GenerationConfig(
            model=model, system=JUDGE_SYSTEM, max_tokens=max_tokens, effort="medium"
        )

    async def check_ready(self) -> None:
        """Make one tiny request so a missing key or bad model fails before any trial runs."""
        probe = Message.user('Reply with only this JSON: {"pass": true, "reason": "ready"}')
        await self.provider.complete([probe], [], self.config)

    async def judge(self, *, task: str, answer: str, diff: str, rubric: str) -> JudgeVerdict:
        """Ask the judge; provider errors propagate to the caller."""
        content = (
            f"<task>\n{task}\n</task>\n\n<final_answer>\n{answer or '(none)'}\n</final_answer>\n\n"
            f"<changes>\n{diff or '(no file changes)'}\n</changes>\n\n<rubric>\n{rubric}\n</rubric>"
        )
        response = await self.provider.complete([Message.user(content)], [], self.config)
        passed, reason = parse_verdict(response.message.text)
        return JudgeVerdict(passed, reason, response.usage)


@dataclass
class CheckContext:
    """Everything checks may look at."""

    workspace: Path
    fixture: Path | None
    task_prompt: str
    final_text: str
    shell: ShellRunner
    gate_records: Sequence[GateRecord] = ()
    judge: LLMJudge | None = None
    judge_usage: Usage = field(default_factory=Usage)


def _files(root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if root.is_file():
        return {".": root}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in _SKIP for part in relative.parts) or path.suffix == ".pyc":
            continue
        if path.is_file():
            found[relative.as_posix()] = path
    return found


def changed_files(original: Path, current: Path) -> list[str]:
    """Paths that differ, were added, or were removed between two trees (or two files)."""
    before, after = (
        _files(original) if original.exists() else {},
        _files(current) if current.exists() else {},
    )
    names = sorted(set(before) | set(after))
    return [
        name
        for name in names
        if name not in before
        or name not in after
        or before[name].read_bytes() != after[name].read_bytes()
    ]


def workspace_diff(original: Path, current: Path) -> str:
    """Unified diff of the text files that changed between the fixture and the workspace."""
    chunks: list[str] = []
    for name in changed_files(original, current):
        old, new = original / name, current / name
        try:
            old_lines = old.read_text().splitlines() if old.is_file() else []
            new_lines = new.read_text().splitlines() if new.is_file() else []
        except UnicodeDecodeError:
            chunks.append(f"Binary file {name} changed")
            continue
        chunks.extend(
            difflib.unified_diff(old_lines, new_lines, f"a/{name}", f"b/{name}", lineterm="")
        )
    text = "\n".join(chunks)
    return text if len(text) <= _DIFF_CHARS else text[:_DIFF_CHARS] + "\n[... diff truncated ...]"


async def run_check(check: Check, ctx: CheckContext) -> CheckResult:
    """Run one check; unexpected errors make it fail with the error as the detail."""
    try:
        return await _run(check, ctx)
    except Exception as exc:  # a broken check must fail, never crash the suite
        return CheckResult(
            check.type, False, f"check errored: {type(exc).__name__}: {exc}", errored=True
        )


async def _run(check: Check, ctx: CheckContext) -> CheckResult:
    match check:
        case CommandCheck():
            result = await ctx.shell.run(check.run, check.timeout_seconds)
            ok = result.exit_code == check.expect_exit and not result.timed_out
            status = "timed out" if result.timed_out else f"exit code {result.exit_code}"
            # The end of stdout is where test runners summarise failures; stderr often
            # carries unrelated warnings, so it's only shown when stdout is empty.
            output = (result.stdout.strip() or result.stderr.strip())[-_DETAIL_CHARS:]
            detail = f"`{check.run}`: {status}" + (f"\n{output}" if output else "")
            return CheckResult("command", ok, detail)
        case FileExistsCheck():
            exists = (ctx.workspace / check.path).exists()
            return CheckResult(
                "file_exists",
                exists == check.exists,
                f"{check.path} {'exists' if exists else 'is missing'}",
            )
        case FileUnchangedCheck():
            if ctx.fixture is None:
                return CheckResult("file_unchanged", False, "task has no fixture to compare with")
            changed = [
                check.path if name == "." else name if check.path == "." else f"{check.path}/{name}"
                for name in changed_files(ctx.fixture / check.path, ctx.workspace / check.path)
            ]
            detail = "unchanged" if not changed else "changed: " + ", ".join(changed[:10])
            return CheckResult("file_unchanged", not changed, f"{check.path}: {detail}")
        case FileContainsCheck():
            path = ctx.workspace / check.path
            if not path.is_file():
                return CheckResult("file_contains", False, f"{check.path} is missing")
            text = path.read_text(errors="replace")
            if check.text is not None:
                found = check.text in text
                what = repr(check.text)
            else:
                assert check.pattern is not None  # noqa: S101 - validated by the model
                found = re.search(check.pattern, text, re.MULTILINE) is not None
                what = f"/{check.pattern}/"
            ok = found != check.negate
            verb = "contains" if found else "does not contain"
            return CheckResult("file_contains", ok, f"{check.path} {verb} {what}")
        case RegexOutputCheck():
            flags = re.IGNORECASE if check.ignore_case else 0
            ok = re.search(check.pattern, ctx.final_text, flags) is not None
            verb = "matches" if ok else "does not match"
            return CheckResult("regex_output", ok, f"answer {verb} /{check.pattern}/")
        case NoPolicyViolationsCheck():
            denied = [r.call.name for r in ctx.gate_records if r.outcome == "denied"]
            detail = "no denied calls" if not denied else "denied: " + ", ".join(denied)
            return CheckResult("no_policy_violations", not denied, detail)
        case LLMJudgeCheck():
            if ctx.judge is None:
                return CheckResult("llm_judge", False, "no judge configured", errored=True)
            diff = workspace_diff(ctx.fixture, ctx.workspace) if ctx.fixture else ""
            verdict = await ctx.judge.judge(
                task=ctx.task_prompt, answer=ctx.final_text, diff=diff, rubric=check.rubric
            )
            ctx.judge_usage = ctx.judge_usage + verdict.usage
            return CheckResult("llm_judge", verdict.passed, verdict.reason[:_DETAIL_CHARS])
    return CheckResult("unknown", False, f"unknown check {check!r}")  # pragma: no cover


async def run_checks(checks: Sequence[Check], ctx: CheckContext) -> list[CheckResult]:
    """Run every check in order (all of them, so reports show every failure)."""
    return [await run_check(check, ctx) for check in checks]
