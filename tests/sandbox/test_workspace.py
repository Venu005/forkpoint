from pathlib import Path

import pytest

from forkpoint.sandbox.workspace import PathEscapeError, Workspace, prepare_workspace


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("print('hi')\n")
    (root / ".venv" / "lib").mkdir(parents=True)
    (root / ".venv" / "lib" / "big.bin").write_bytes(b"x" * 10)
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    return root


def test_resolve_relative_paths_inside_root(repo: Path) -> None:
    ws = Workspace(repo)
    assert ws.resolve("src/app.py") == repo.resolve() / "src" / "app.py"
    assert ws.resolve(".") == repo.resolve()
    assert ws.resolve("src/../src/app.py") == repo.resolve() / "src" / "app.py"
    assert ws.relative(repo / "src" / "app.py") == "src/app.py"


@pytest.mark.parametrize("path", ["../outside.txt", "src/../../x", "/etc/passwd", "~/.ssh/id_rsa"])
def test_resolve_rejects_escapes(repo: Path, path: str) -> None:
    with pytest.raises(PathEscapeError):
        Workspace(repo).resolve(path)


def test_absolute_path_inside_root_is_allowed(repo: Path) -> None:
    ws = Workspace(repo)
    inside = str(repo.resolve() / "src" / "app.py")
    assert ws.resolve(inside) == Path(inside)


def test_symlink_pointing_outside_is_rejected(repo: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    (repo / "link.txt").symlink_to(secret)
    (repo / "linkdir").symlink_to(tmp_path)
    ws = Workspace(repo)
    with pytest.raises(PathEscapeError):
        ws.resolve("link.txt")
    with pytest.raises(PathEscapeError):
        ws.resolve("linkdir/secret.txt")


def test_workspace_requires_existing_directory(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        Workspace(tmp_path / "missing")


def test_prepare_none_uses_repo_in_place(repo: Path, tmp_path: Path) -> None:
    ws = prepare_workspace(repo, "none", tmp_path / "sandboxes")
    assert ws.root == repo.resolve()
    assert ws.is_copy is False


@pytest.mark.parametrize("mode", ["workdir", "docker"])
def test_prepare_copy_modes_copy_repo_and_skip_heavy_dirs(
    repo: Path, tmp_path: Path, mode: str
) -> None:
    ws = prepare_workspace(repo, mode, tmp_path / "sandboxes")  # type: ignore[arg-type]
    assert ws.is_copy is True
    assert ws.root != repo.resolve()
    assert ws.root.is_relative_to((tmp_path / "sandboxes").resolve())
    assert (ws.root / "src" / "app.py").read_text() == "print('hi')\n"
    assert (ws.root / ".git" / "HEAD").exists()  # git history kept for diffs
    assert not (ws.root / ".venv").exists()
    # editing the copy leaves the original untouched
    (ws.root / "src" / "app.py").write_text("changed")
    assert (repo / "src" / "app.py").read_text() == "print('hi')\n"


def test_prepare_rejects_missing_repo(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        prepare_workspace(tmp_path / "nope", "workdir", tmp_path / "sandboxes")
