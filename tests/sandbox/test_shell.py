import asyncio
import shutil
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from forkpoint.sandbox.shell import (
    DockerShell,
    LocalShell,
    SandboxError,
    ShellResult,
    minimal_env,
    python_shim_dir,
)


async def test_local_shell_runs_in_workspace(tmp_path: Path) -> None:
    (tmp_path / "hello.txt").write_text("hi")
    result = await LocalShell(tmp_path).run("ls && echo err >&2 && exit 3", timeout=10)
    assert result.exit_code == 3
    assert "hello.txt" in result.stdout
    assert result.stderr.strip() == "err"
    assert result.timed_out is False


async def test_local_shell_hides_api_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    result = await LocalShell(tmp_path).run("env", timeout=10)
    assert "sk-ant-secret" not in result.stdout
    assert "aws-secret" not in result.stdout
    assert "PATH=" in result.stdout


async def test_timeout_kills_the_whole_process_group(tmp_path: Path) -> None:
    start = time.monotonic()
    result = await LocalShell(tmp_path).run("sleep 30 & sleep 30; echo never", timeout=0.3)
    assert time.monotonic() - start < 5
    assert result.timed_out is True
    assert "never" not in result.stdout


def test_minimal_env_keeps_only_allowlist() -> None:
    env = minimal_env({"PATH": "/bin", "OPENAI_API_KEY": "x", "HOME": "/h"})
    assert env == {"PATH": "/bin", "HOME": "/h", "TERM": "dumb"}


def test_render_formats_for_model() -> None:
    assert ShellResult(0, "out\n", "").render() == "exit code 0\nstdout:\nout"
    assert ShellResult(-9, "", "", timed_out=True).render() == "timed out"


class FakeDocker:
    def __init__(self, results: list[ShellResult]) -> None:
        self.results = results
        self.calls: list[tuple[list[str], float]] = []

    async def __call__(self, argv: Sequence[str], timeout: float) -> ShellResult:
        self.calls.append((list(argv), timeout))
        return self.results.pop(0)


async def test_docker_shell_lifecycle_and_lockdown(tmp_path: Path) -> None:
    fake = FakeDocker([ShellResult(0, "cid", ""), ShellResult(0, "ok", ""), ShellResult(0, "", "")])
    async with DockerShell(tmp_path, image="img:1", runner=fake) as shell:
        result = await shell.run("pytest -q", timeout=60)
    assert result.stdout == "ok"
    start, exec_, stop = (c[0] for c in fake.calls)
    assert start[:2] == ["docker", "run"]
    for flag in ("--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges"):
        assert flag in start
    assert f"--volume={tmp_path}:/workspace" in start
    assert start[-3:] == ["img:1", "sleep", "infinity"]
    assert exec_[:3] == ["docker", "exec", shell.name]
    assert exec_[3:7] == ["timeout", "-s", "KILL", "60"]
    assert exec_[-3:] == ["sh", "-c", "pytest -q"]
    assert stop == ["docker", "rm", "--force", shell.name]


async def test_docker_shell_reports_kill_as_timeout(tmp_path: Path) -> None:
    fake = FakeDocker([ShellResult(0, "", ""), ShellResult(137, "", ""), ShellResult(0, "", "")])
    async with DockerShell(tmp_path, runner=fake) as shell:
        result = await shell.run("sleep 100", timeout=1)
    assert result.timed_out is True


async def test_docker_start_failure_is_clear(tmp_path: Path) -> None:
    fake = FakeDocker([ShellResult(1, "", "Cannot connect to the Docker daemon")])
    with pytest.raises(SandboxError, match="Docker daemon"):
        async with DockerShell(tmp_path, runner=fake):
            pass


async def test_docker_run_before_start_fails(tmp_path: Path) -> None:
    with pytest.raises(SandboxError, match="before the container"):
        await DockerShell(tmp_path).run("ls", timeout=5)


def _docker_usable() -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(["docker", "info"], capture_output=True, check=False, timeout=20)  # noqa: S607
    return probe.returncode == 0


@pytest.mark.docker
@pytest.mark.skipif(not _docker_usable(), reason="Docker not available")
async def test_docker_shell_for_real(tmp_path: Path) -> None:  # pragma: no cover
    (tmp_path / "f.txt").write_text("inside")
    async with DockerShell(tmp_path, image="alpine:3") as shell:
        result = await shell.run("cat f.txt && wget -q -T 3 http://example.com || echo offline", 60)
    assert "inside" in result.stdout
    assert "offline" in result.stdout


async def test_cancelling_a_command_kills_it(tmp_path: Path) -> None:
    marker = tmp_path / "finished"
    task = asyncio.create_task(LocalShell(tmp_path).run(f"sleep 1 && touch {marker}", timeout=30))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(1.2)
    assert not marker.exists()


async def test_python_shim_gives_python_and_pytest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    shim = python_shim_dir()
    shell = LocalShell(tmp_path, extra_path=[shim])
    result = await shell.run(
        "python -c 'import sys; print(sys.executable)' && python3 -m pytest --version", 30
    )
    assert result.exit_code == 0, result.render()
    assert "pytest" in (result.stdout + result.stderr)
    assert python_shim_dir() == shim  # cached and idempotent
    plain = await LocalShell(tmp_path).run("echo $PATH", 10)
    assert shim not in plain.stdout  # normal runs keep the user's PATH
