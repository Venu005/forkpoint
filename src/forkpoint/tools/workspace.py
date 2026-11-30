"""File and shell tools bound to one workspace.

Every path goes through :meth:`Workspace.resolve`, so no tool can reach outside the
workspace. Messages use workspace-relative paths so host paths never leak to the model.
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from forkpoint.errors import ToolError
from forkpoint.sandbox.workspace import PathEscapeError
from forkpoint.tools.registry import Tool, tool

if TYPE_CHECKING:
    from forkpoint.sandbox.shell import ShellRunner
    from forkpoint.sandbox.workspace import Workspace

SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".tox",
    }
)
MAX_FILE_BYTES = 2_000_000
MAX_SHELL_TIMEOUT = 600
_MAX_LINE_CHARS = 2_000
_BINARY_SNIFF_BYTES = 8_192


def _is_binary(path: Path) -> bool:
    with path.open("rb") as handle:
        return b"\0" in handle.read(_BINARY_SNIFF_BYTES)


def workspace_tools(workspace: Workspace, shell: ShellRunner) -> list[Tool]:  # noqa: PLR0915
    """Build the coding tools for ``workspace``; shell commands go through ``shell``."""

    def resolve(path: str) -> Path:
        try:
            return workspace.resolve(path)
        except PathEscapeError as exc:
            raise ToolError(f"{exc}. Use paths relative to the workspace root.") from exc

    def existing_file(path: str) -> Path:
        target = resolve(path)
        if not target.exists():
            raise ToolError(f"{path} does not exist")
        if not target.is_file():
            raise ToolError(f"{path} is not a file")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ToolError(f"{path} is larger than {MAX_FILE_BYTES:,} bytes")
        if _is_binary(target):
            raise ToolError(f"{path} looks like a binary file")
        return target

    @tool
    def read_file(path: str, offset: int = 1, limit: int = 2000) -> str:
        """Read a text file, with line numbers.

        Args:
            path: File path relative to the workspace root.
            offset: First line to return (1-based).
            limit: Maximum number of lines to return.
        """
        target = existing_file(path)
        lines = target.read_text(errors="replace").splitlines()
        start = max(offset, 1)
        chosen = lines[start - 1 : start - 1 + max(limit, 1)]
        if not chosen:
            return f"{path} has {len(lines)} lines; nothing at line {start}."
        numbered = "\n".join(
            f"{number:>6}\t{line[:_MAX_LINE_CHARS]}"
            for number, line in enumerate(chosen, start=start)
        )
        remaining = len(lines) - (start - 1 + len(chosen))
        if remaining > 0:
            numbered += f"\n[{remaining} more lines; use offset={start + len(chosen)}]"
        return numbered

    @tool
    def write_file(path: str, content: str) -> str:
        """Create or overwrite a file with the given content. Parent folders are created.

        Args:
            path: File path relative to the workspace root.
            content: The complete new file content.
        """
        target = resolve(path)
        if target.is_dir():
            raise ToolError(f"{path} is a directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return f"Wrote {len(content):,} characters to {workspace.relative(target)}"

    @tool
    def edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        """Replace exact text in a file. old_text must match exactly once unless replace_all.

        Args:
            path: File path relative to the workspace root.
            old_text: Exact text to find, including whitespace and indentation.
            new_text: Replacement text.
            replace_all: Replace every occurrence instead of requiring exactly one.
        """
        target = existing_file(path)
        if old_text == new_text:
            raise ToolError("old_text and new_text are identical; nothing to change")
        if not old_text:
            raise ToolError("old_text is empty; use write_file to create content")
        text = target.read_text()
        count = text.count(old_text)
        if count == 0:
            raise ToolError(f"old_text not found in {path}. Read the file and copy it exactly.")
        if count > 1 and not replace_all:
            raise ToolError(
                f"old_text appears {count} times in {path}. Include more surrounding lines "
                "to make it unique, or set replace_all=true."
            )
        target.write_text(text.replace(old_text, new_text))
        return f"Replaced {count if replace_all else 1} occurrence(s) in {path}"

    @tool
    def list_dir(path: str = ".", max_entries: int = 500) -> str:
        """List a directory. Folders end with '/'. Version-control and cache folders are hidden.

        Args:
            path: Directory relative to the workspace root.
            max_entries: Stop after this many entries.
        """
        target = resolve(path)
        if not target.is_dir():
            raise ToolError(f"{path} is not a directory")
        entries = sorted(
            (f"{child.name}/" if child.is_dir() else child.name)
            for child in target.iterdir()
            if child.name not in SKIP_DIRS
        )
        if not entries:
            return "(empty)"
        shown = entries[:max_entries]
        more = len(entries) - len(shown)
        return "\n".join(shown) + (f"\n[{more} more entries]" if more else "")

    @tool
    def grep(
        pattern: str,
        path: str = ".",
        glob: str = "*",
        ignore_case: bool = False,
        max_results: int = 200,
    ) -> str:
        """Search file contents with a regular expression. Returns path:line: text matches.

        Args:
            pattern: Python regular expression.
            path: Directory or file to search, relative to the workspace root.
            glob: Only search files whose name matches this pattern, e.g. '*.py'.
            ignore_case: Case-insensitive matching.
            max_results: Stop after this many matches.
        """
        try:
            regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as exc:
            raise ToolError(f"invalid regular expression: {exc}") from exc
        base = resolve(path)
        if base.is_file():
            files = [base]
        else:
            files = []
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                files.extend(Path(dirpath) / name for name in sorted(filenames))

        matches: list[str] = []
        for file in files:
            if not fnmatch.fnmatch(file.name, glob):
                continue
            try:
                safe = workspace.resolve(str(file))
            except PathEscapeError:
                continue  # symlink pointing outside the workspace
            if safe.stat().st_size > MAX_FILE_BYTES or _is_binary(safe):
                continue
            for number, line in enumerate(safe.read_text(errors="replace").splitlines(), 1):
                if regex.search(line):
                    matches.append(f"{workspace.relative(safe)}:{number}: {line.strip()[:300]}")
                    if len(matches) >= max_results:
                        return "\n".join(matches) + f"\n[stopped at {max_results} matches]"
        return "\n".join(matches) if matches else "No matches."

    @tool
    async def run_shell(command: str, timeout_seconds: int = 120) -> str:
        """Run a shell command in the workspace root and return its exit code and output.

        Args:
            command: Command for /bin/sh, e.g. 'python -m pytest -q'.
            timeout_seconds: Kill the command after this many seconds (max 600).
        """
        timeout = min(max(timeout_seconds, 1), MAX_SHELL_TIMEOUT)
        result = await shell.run(command, timeout)
        return result.render()

    return [read_file, write_file, edit_file, list_dir, grep, run_shell]
