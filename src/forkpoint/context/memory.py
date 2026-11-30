"""Project notes: standing instructions a project gives every agent run.

The first of ``FORKPOINT.md`` or ``AGENTS.md`` found at the workspace root is appended to
the system prompt. Because it becomes part of the recorded run config, replay and fork
see exactly the notes the original run saw.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

NOTE_FILES = ("FORKPOINT.md", "AGENTS.md")
MAX_NOTE_CHARS = 20_000


def load_project_notes(root: Path) -> tuple[str, str] | None:
    """Return ``(file name, text)`` of the first notes file in ``root``, if any."""
    for name in NOTE_FILES:
        path = root / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if len(text) > MAX_NOTE_CHARS:
                text = text[:MAX_NOTE_CHARS] + "\n[... truncated ...]"
            return name, text
    return None


def with_project_notes(system: str | None, root: Path) -> str | None:
    """``system`` with the project's notes appended under a clear heading."""
    notes = load_project_notes(root)
    if notes is None:
        return system
    name, text = notes
    section = f"# Project notes ({name})\n\n{text}"
    return f"{system}\n\n{section}" if system else section
