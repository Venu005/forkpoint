"""The eval task format (``task.yaml``) and loading a suite of tasks."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, model_validator

from forkpoint.errors import ConfigError

Difficulty = Literal["easy", "medium", "hard"]
_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class _Check(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _relative(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts:
        raise ValueError(f"check paths must stay inside the workspace: {path!r}")
    return path


class CommandCheck(_Check):
    """Run a command in the workspace; pass on the expected exit code."""

    type: Literal["command"] = "command"
    run: str
    expect_exit: int = 0
    timeout_seconds: float = Field(default=300.0, gt=0)


class FileExistsCheck(_Check):
    """A file exists (or, with ``exists: false``, doesn't)."""

    type: Literal["file_exists"] = "file_exists"
    path: str
    exists: bool = True

    @model_validator(mode="after")
    def _inside(self) -> Self:
        _relative(self.path)
        return self


class FileUnchangedCheck(_Check):
    """A file or directory is identical to the original fixture (``.`` = everything)."""

    type: Literal["file_unchanged"] = "file_unchanged"
    path: str = "."

    @model_validator(mode="after")
    def _inside(self) -> Self:
        _relative(self.path)
        return self


class FileContainsCheck(_Check):
    """A file contains ``text`` or matches the regex ``pattern`` (``negate`` flips it)."""

    type: Literal["file_contains"] = "file_contains"
    path: str
    text: str | None = None
    pattern: str | None = None
    negate: bool = False

    @model_validator(mode="after")
    def _one_matcher(self) -> Self:
        _relative(self.path)
        if (self.text is None) == (self.pattern is None):
            raise ValueError("file_contains needs exactly one of 'text' or 'pattern'")
        return self


class RegexOutputCheck(_Check):
    """The agent's final answer matches ``pattern``."""

    type: Literal["regex_output"] = "regex_output"
    pattern: str
    ignore_case: bool = True


class NoPolicyViolationsCheck(_Check):
    """The agent never had a tool call denied by the policy."""

    type: Literal["no_policy_violations"] = "no_policy_violations"


class LLMJudgeCheck(_Check):
    """A judge model grades the answer and the file changes against ``rubric``."""

    type: Literal["llm_judge"] = "llm_judge"
    rubric: str


Check = Annotated[
    CommandCheck
    | FileExistsCheck
    | FileUnchangedCheck
    | FileContainsCheck
    | RegexOutputCheck
    | NoPolicyViolationsCheck
    | LLMJudgeCheck,
    Field(discriminator="type"),
]


class Budget(BaseModel):
    """Limits for one trial."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_steps: int = Field(default=25, gt=0)
    max_cost_usd: float | None = Field(default=None, gt=0)
    max_time_seconds: float | None = Field(default=600.0, gt=0)


class EvalTask(BaseModel):
    """One benchmark task."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    prompt: str
    description: str = ""
    fixture: str | None = "repo"
    checks: list[Check] = Field(min_length=1)
    budget: Budget = Budget()
    tags: list[str] = Field(default_factory=list)
    difficulty: Difficulty = "medium"
    policy: str | None = None
    system: str | None = None
    _dir: Path = PrivateAttr(default=Path())

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if not _ID.match(self.id):
            raise ValueError(f"task id {self.id!r} must be lowercase letters, digits and dashes")
        if all(isinstance(c, LLMJudgeCheck) for c in self.checks):
            raise ValueError("a task needs at least one deterministic check besides llm_judge")
        return self

    @property
    def directory(self) -> Path:
        """The folder the task was loaded from."""
        return self._dir

    @property
    def fixture_path(self) -> Path | None:
        """The fixture project copied into each trial's workspace."""
        return self._dir / self.fixture if self.fixture else None

    @property
    def policy_path(self) -> Path | None:
        """A task-specific policy file, if any."""
        return self._dir / self.policy if self.policy else None


def load_task(task_dir: Path) -> EvalTask:
    """Load ``task_dir/task.yaml``.

    Raises:
        ConfigError: The file is missing or invalid, or its fixture folder is missing.
    """
    path = task_dir / "task.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        task = EvalTask.model_validate(data)
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"{path} is not a valid task: {problems}") from exc
    task._dir = task_dir.resolve()
    if task.fixture_path is not None and not task.fixture_path.is_dir():
        raise ConfigError(f"{path}: fixture folder {task.fixture!r} does not exist")
    return task


def load_suite(
    path: Path, *, task_glob: str | None = None, tags: set[str] | None = None
) -> list[EvalTask]:
    """Load one task folder, or every ``*/task.yaml`` under ``path``, optionally filtered.

    Raises:
        ConfigError: No tasks were found, a task is invalid, or two tasks share an id.
    """
    if (path / "task.yaml").is_file():
        tasks = [load_task(path)]
    else:
        tasks = [load_task(p.parent) for p in sorted(path.glob("*/task.yaml"))]
    if task_glob:
        tasks = [t for t in tasks if fnmatch.fnmatchcase(t.id, task_glob)]
    if tags:
        tasks = [t for t in tasks if tags & set(t.tags)]
    if not tasks:
        raise ConfigError(f"no eval tasks found in {path}")
    seen: set[str] = set()
    for task in tasks:
        if task.id in seen:
            raise ConfigError(f"duplicate task id {task.id!r}")
        seen.add(task.id)
    return tasks
