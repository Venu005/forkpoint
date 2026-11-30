from pathlib import Path

from forkpoint.context.memory import MAX_NOTE_CHARS, load_project_notes, with_project_notes


def test_no_notes(tmp_path: Path) -> None:
    assert load_project_notes(tmp_path) is None
    assert with_project_notes("base", tmp_path) == "base"


def test_forkpoint_md_preferred_over_agents_md(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("agents notes")
    assert load_project_notes(tmp_path) == ("AGENTS.md", "agents notes")
    (tmp_path / "FORKPOINT.md").write_text("  run tests with make test  \n")
    assert load_project_notes(tmp_path) == ("FORKPOINT.md", "run tests with make test")
    assert (
        with_project_notes("base", tmp_path)
        == "base\n\n# Project notes (FORKPOINT.md)\n\nrun tests with make test"
    )
    assert (
        with_project_notes(None, tmp_path)
        == "# Project notes (FORKPOINT.md)\n\nrun tests with make test"
    )


def test_long_notes_truncated(tmp_path: Path) -> None:
    (tmp_path / "FORKPOINT.md").write_text("x" * (MAX_NOTE_CHARS + 50))
    notes = load_project_notes(tmp_path)
    assert notes is not None
    assert notes[1].endswith("[... truncated ...]")
