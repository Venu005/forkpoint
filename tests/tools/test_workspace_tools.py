from pathlib import Path

import pytest

from forkpoint.models import ToolCall, ToolResult
from forkpoint.sandbox.shell import LocalShell
from forkpoint.sandbox.workspace import Workspace
from forkpoint.tools import ToolRegistry
from forkpoint.tools.workspace import workspace_tools


@pytest.fixture
def root(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "math.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "README.md").write_text("# demo\nadd numbers\n")
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("add = secret\n")
    (repo / "blob.bin").write_bytes(b"\x00\x01add")
    return repo


@pytest.fixture
def registry(root: Path) -> ToolRegistry:
    return ToolRegistry(workspace_tools(Workspace(root), LocalShell(root)))


async def run(registry: ToolRegistry, name: str, **arguments: object) -> ToolResult:
    return await registry.execute(ToolCall(id="c", name=name, arguments=dict(arguments)))


async def test_tool_names(registry: ToolRegistry) -> None:
    assert [s.name for s in registry.specs()] == [
        "edit_file",
        "grep",
        "list_dir",
        "read_file",
        "run_shell",
        "write_file",
    ]


async def test_read_file_numbers_lines_and_pages(registry: ToolRegistry) -> None:
    result = await run(registry, "read_file", path="pkg/math.py")
    assert result.content == "     1\tdef add(a, b):\n     2\t    return a - b"
    page = await run(registry, "read_file", path="pkg/math.py", offset=1, limit=1)
    assert "[1 more lines; use offset=2]" in page.content
    past_end = await run(registry, "read_file", path="pkg/math.py", offset=10)
    assert "nothing at line 10" in past_end.content


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("missing.py", "does not exist"),
        ("pkg", "is not a file"),
        ("blob.bin", "binary"),
        ("../outside.txt", "outside the workspace"),
    ],
)
async def test_read_file_errors(registry: ToolRegistry, path: str, message: str) -> None:
    result = await run(registry, "read_file", path=path)
    assert result.is_error
    assert message in result.content
    assert str(Path.home()) not in result.content  # no host paths leak


async def test_write_file_creates_parents(registry: ToolRegistry, root: Path) -> None:
    result = await run(registry, "write_file", path="new/dir/x.py", content="x = 1\n")
    assert result.content == "Wrote 6 characters to new/dir/x.py"
    assert (root / "new" / "dir" / "x.py").read_text() == "x = 1\n"
    escaped = await run(registry, "write_file", path="../evil.py", content="x")
    assert escaped.is_error
    assert not (root.parent / "evil.py").exists()
    on_dir = await run(registry, "write_file", path="pkg", content="x")
    assert on_dir.is_error


async def test_edit_file_exact_single_match(registry: ToolRegistry, root: Path) -> None:
    ok = await run(registry, "edit_file", path="pkg/math.py", old_text="a - b", new_text="a + b")
    assert ok.content == "Replaced 1 occurrence(s) in pkg/math.py"
    assert "return a + b" in (root / "pkg" / "math.py").read_text()


async def test_edit_file_ambiguous_and_missing(registry: ToolRegistry, root: Path) -> None:
    (root / "dup.py").write_text("x = 1\nx = 1\n")
    ambiguous = await run(registry, "edit_file", path="dup.py", old_text="x = 1", new_text="x = 2")
    assert ambiguous.is_error
    assert "appears 2 times" in ambiguous.content
    everywhere = await run(
        registry, "edit_file", path="dup.py", old_text="x = 1", new_text="x = 2", replace_all=True
    )
    assert everywhere.content == "Replaced 2 occurrence(s) in dup.py"
    missing = await run(registry, "edit_file", path="dup.py", old_text="nope", new_text="y")
    assert "not found" in missing.content
    same = await run(registry, "edit_file", path="dup.py", old_text="x", new_text="x")
    assert "identical" in same.content
    empty = await run(registry, "edit_file", path="dup.py", old_text="", new_text="y")
    assert "empty" in empty.content


async def test_list_dir_hides_git(registry: ToolRegistry, root: Path) -> None:
    result = await run(registry, "list_dir")
    assert result.content.splitlines() == ["README.md", "blob.bin", "pkg/"]
    (root / "empty").mkdir()
    assert (await run(registry, "list_dir", path="empty")).content == "(empty)"
    limited = await run(registry, "list_dir", max_entries=1)
    assert "[3 more entries]" in limited.content
    not_dir = await run(registry, "list_dir", path="README.md")
    assert not_dir.is_error


async def test_grep_skips_git_binary_and_respects_glob(registry: ToolRegistry) -> None:
    result = await run(registry, "grep", pattern="add")
    lines = result.content.splitlines()
    assert "README.md:2: add numbers" in lines
    assert "pkg/math.py:1: def add(a, b):" in lines
    assert not any(line.startswith((".git", "blob.bin")) for line in lines)
    only_py = await run(registry, "grep", pattern="ADD", glob="*.py", ignore_case=True)
    assert only_py.content == "pkg/math.py:1: def add(a, b):"
    single_file = await run(registry, "grep", pattern="demo", path="README.md")
    assert single_file.content == "README.md:1: # demo"
    assert (await run(registry, "grep", pattern="zzz")).content == "No matches."
    capped = await run(registry, "grep", pattern="a", max_results=1)
    assert "[stopped at 1 matches]" in capped.content
    bad = await run(registry, "grep", pattern="(")
    assert "invalid regular expression" in bad.content


async def test_grep_ignores_symlinks_pointing_outside(registry: ToolRegistry, root: Path) -> None:
    secret = root.parent / "secret.txt"
    secret.write_text("add the password")
    (root / "leak.txt").symlink_to(secret)
    result = await run(registry, "grep", pattern="password")
    assert result.content == "No matches."


async def test_run_shell_reports_exit_code_and_output(registry: ToolRegistry) -> None:
    result = await run(registry, "run_shell", command="cat README.md; exit 2")
    assert result.content.startswith("exit code 2")
    assert "# demo" in result.content
    timed = await run(registry, "run_shell", command="sleep 5", timeout_seconds=1)
    assert timed.content == "timed out"
