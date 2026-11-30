"""Git snapshots of a sandbox workspace, so a fork can restore the files of any step.

Snapshots go into a separate bare repository per run. The project's own ``.git`` is
never touched (git always skips paths named ``.git``), and the project's ``.gitignore``
is respected, so ignored build output isn't snapshotted.
"""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

from forkpoint.errors import ForkpointError
from forkpoint.sandbox.shell import run_process
from forkpoint.sandbox.workspace import COPY_IGNORE

if TYPE_CHECKING:
    from pathlib import Path

_GIT_TIMEOUT = 120.0
_IDENTITY = {
    "GIT_AUTHOR_NAME": "forkpoint",
    "GIT_AUTHOR_EMAIL": "forkpoint@localhost",
    "GIT_COMMITTER_NAME": "forkpoint",
    "GIT_COMMITTER_EMAIL": "forkpoint@localhost",
}


class SnapshotError(ForkpointError):
    """A git snapshot operation failed."""


def git_available() -> bool:
    """Whether a ``git`` executable is on PATH."""
    return shutil.which("git") is not None


class WorkspaceSnapshots:
    """Commits the state of ``root`` into the bare repository ``git_dir``."""

    def __init__(self, root: Path, git_dir: Path) -> None:
        """Snapshot ``root`` into ``git_dir`` (created by :meth:`init`)."""
        self.root = root
        self.git_dir = git_dir

    async def _git(self, *args: str, work_tree: Path | None = None) -> str:
        env = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
        env.update(_IDENTITY)
        argv = [
            "git",
            f"--git-dir={self.git_dir}",
            f"--work-tree={work_tree or self.root}",
            "-c", "commit.gpgsign=false",
            "-c", "core.autocrlf=false",
            *args,
        ]  # fmt: skip
        result = await run_process(argv, cwd=work_tree or self.root, env=env, timeout=_GIT_TIMEOUT)
        if result.exit_code != 0:
            raise SnapshotError(f"git {args[0]} failed: {result.stderr.strip() or result.stdout}")
        return result.stdout.strip()

    async def init(self) -> None:
        """Create the bare repository."""
        self.git_dir.parent.mkdir(parents=True, exist_ok=True)
        result = await run_process(
            ["git", "init", "--quiet", "--bare", str(self.git_dir)],
            cwd=None,
            env=None,
            timeout=_GIT_TIMEOUT,
        )
        if result.exit_code != 0:
            raise SnapshotError(f"git init failed: {result.stderr.strip()}")
        # Caches and build output are noise in snapshots even when the project
        # has no .gitignore (e.g. __pycache__ created by running the tests).
        exclude = self.git_dir / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("\n".join([*(f"{name}/" for name in COPY_IGNORE), "*.pyc", ""]))

    async def snapshot(self, message: str) -> str:
        """Commit the current files and return the commit id."""
        await self._git("add", "--all")
        await self._git("commit", "--quiet", "--allow-empty", "--no-verify", "-m", message)
        return await self._git("rev-parse", "HEAD")

    async def diff(self, before: str, after: str) -> str:
        """Unified diff of the files between two snapshots."""
        return await self._git("diff", "--no-color", before, after)

    async def restore_into(self, commit: str, target: Path) -> None:
        """Make ``target`` (a copy of the workspace) match the snapshot ``commit`` exactly."""
        await self._git("reset", "--quiet", "--hard", commit, work_tree=target)
        await self._git("clean", "--quiet", "-d", "--force", work_tree=target)
