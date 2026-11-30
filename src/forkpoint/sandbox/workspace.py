"""Where the agent works, and the rule that it never touches anything outside it.

``Workspace.resolve`` is the single choke point every file tool goes through: it
resolves ``..`` and symlinks first, then refuses any path that lands outside the root.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from forkpoint.errors import ForkpointError

SandboxMode = Literal["none", "workdir", "docker"]

# Large or machine-specific directories that are not worth copying into a sandbox.
COPY_IGNORE = (
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".tox",
    "dist",
    "build",
)


class PathEscapeError(ForkpointError):
    """A path resolved to somewhere outside the workspace."""


class Workspace:
    """A directory the agent may read and write, and nothing beyond it."""

    def __init__(self, root: Path, *, is_copy: bool = False) -> None:
        """Wrap ``root``.

        Raises:
            NotADirectoryError: ``root`` does not exist or is not a directory.
        """
        resolved = root.expanduser().resolve()
        if not resolved.is_dir():
            raise NotADirectoryError(f"workspace root {root} is not a directory")
        self.root = resolved
        self.is_copy = is_copy

    def resolve(self, path: str) -> Path:
        """Turn a path from the model into an absolute path inside the workspace.

        Relative paths are taken from the root. Symlinks are followed before checking,
        so a link pointing outside the workspace is rejected too.

        Raises:
            PathEscapeError: The path resolves outside the workspace.
        """
        if path.startswith("~"):
            raise PathEscapeError(f"{path!r} refers to a home directory, outside the workspace")
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root):
            raise PathEscapeError(f"{path!r} is outside the workspace")
        return resolved

    def relative(self, path: Path) -> str:
        """``path`` relative to the root, with forward slashes."""
        return path.resolve().relative_to(self.root).as_posix()


def prepare_workspace(repo: Path, mode: SandboxMode, dest_root: Path) -> Workspace:
    """Create the workspace for a run.

    ``none`` works on ``repo`` in place. ``workdir`` and ``docker`` copy it to a new
    directory under ``dest_root`` first, so the original is never modified.

    Raises:
        NotADirectoryError: ``repo`` is not a directory.
    """
    source = repo.expanduser().resolve()
    if not source.is_dir():
        raise NotADirectoryError(f"repo {repo} is not a directory")
    if mode == "none":
        return Workspace(source)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    target = dest_root.expanduser().resolve() / f"{stamp}-{uuid4().hex[:8]}" / source.name
    shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(*COPY_IGNORE))
    return Workspace(target, is_copy=True)
