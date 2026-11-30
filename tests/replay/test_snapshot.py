import shutil
from pathlib import Path

import pytest

from forkpoint.replay.snapshot import SnapshotError, WorkspaceSnapshots, git_available

pytestmark = pytest.mark.skipif(not git_available(), reason="git not installed")


async def test_snapshot_restore_and_diff(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".git").mkdir(parents=True)
    (ws / ".git" / "HEAD").write_text("project's own git\n")
    (ws / ".gitignore").write_text("build/\n")
    (ws / "a.py").write_text("v1\n")
    snaps = WorkspaceSnapshots(ws, tmp_path / "snaps.git")
    await snaps.init()
    first = await snaps.snapshot("before step 1")

    (ws / "a.py").write_text("v2\n")
    (ws / "new.py").write_text("added\n")
    (ws / "build").mkdir()
    (ws / "build" / "out.bin").write_text("ignored")
    second = await snaps.snapshot("before step 2")
    assert first != second
    diff = await snaps.diff(first, second)
    assert "-v1" in diff
    assert "+v2" in diff
    assert "new.py" in diff
    assert "build/out.bin" not in diff

    # restore a copy of the current workspace back to the first snapshot
    copy = tmp_path / "copy"
    shutil.copytree(ws, copy)
    await snaps.restore_into(first, copy)
    assert (copy / "a.py").read_text() == "v1\n"
    assert not (copy / "new.py").exists()
    assert (copy / ".git" / "HEAD").read_text() == "project's own git\n"  # untouched
    assert (ws / "a.py").read_text() == "v2\n"  # original untouched


async def test_bad_commit_raises(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    snaps = WorkspaceSnapshots(ws, tmp_path / "snaps.git")
    await snaps.init()
    with pytest.raises(SnapshotError, match="reset failed"):
        await snaps.restore_into("deadbeef", ws)


async def test_caches_are_never_snapshotted(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    snaps = WorkspaceSnapshots(ws, tmp_path / "snaps.git")
    await snaps.init()
    first = await snaps.snapshot("1")
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"\x00")
    (ws / "stray.pyc").write_bytes(b"\x00")
    (ws / "real.py").write_text("x = 1\n")
    second = await snaps.snapshot("2")
    diff = await snaps.diff(first, second)
    assert "real.py" in diff
    assert "pyc" not in diff
