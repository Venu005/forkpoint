"""Running shell commands for the agent.

Two runners share one interface:

* :class:`LocalShell` runs in the workspace on this machine with a minimal environment
  (no API keys) and a hard timeout that kills the whole process group.
* :class:`DockerShell` runs every command in one container per run, with no network,
  dropped capabilities and resource limits. This is the real isolation boundary;
  the local runner relies on the workspace copy and the policy instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import signal
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from forkpoint.errors import ForkpointError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence
    from types import TracebackType

# Environment variables passed through to commands. Everything else (API keys,
# tokens, cloud credentials) is dropped.
ENV_ALLOWLIST = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ")
DEFAULT_IMAGE = "python:3.12-slim"
_KILL_GRACE_SECONDS = 5.0


class SandboxError(ForkpointError):
    """The sandbox could not be started or used."""


@dataclass(frozen=True)
class ShellResult:
    """The outcome of one command."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    def render(self) -> str:
        """Format for the model: exit code first, then the output streams."""
        status = "timed out" if self.timed_out else f"exit code {self.exit_code}"
        parts = [status]
        if self.stdout:
            parts.append(f"stdout:\n{self.stdout.rstrip()}")
        if self.stderr:
            parts.append(f"stderr:\n{self.stderr.rstrip()}")
        return "\n".join(parts)


class ShellRunner(Protocol):
    """Runs a shell command inside the workspace."""

    async def run(self, command: str, timeout: float) -> ShellResult:
        """Run ``command`` and return its result; never raises for command failures."""
        ...


def minimal_env(source: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment commands get: an allowlist of harmless variables."""
    env = os.environ if source is None else source
    kept = {key: env[key] for key in ENV_ALLOWLIST if key in env}
    kept["TERM"] = "dumb"
    return kept


async def run_process(
    argv: Sequence[str], *, cwd: Path | None, env: Mapping[str, str] | None, timeout: float
) -> ShellResult:
    """Run ``argv`` with a timeout, killing its whole process group on expiry."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,  # own process group, so we can kill children too
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except asyncio.CancelledError:
        # The run was cancelled (e.g. wall-clock budget): don't leave the command running.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        raise
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        stdout, stderr = await asyncio.wait_for(process.communicate(), _KILL_GRACE_SECONDS)
        return ShellResult(
            exit_code=-9,
            stdout=stdout.decode(errors="replace"),
            stderr=stderr.decode(errors="replace"),
            timed_out=True,
        )
    return ShellResult(
        exit_code=process.returncode if process.returncode is not None else -1,
        stdout=stdout.decode(errors="replace"),
        stderr=stderr.decode(errors="replace"),
    )


def python_shim_dir() -> str:
    """A folder whose ``python`` and ``python3`` run the interpreter Forkpoint runs on.

    Evals put it first on PATH so grading (and benchmark agents) get a Python with pytest
    however Forkpoint was installed, and even where no plain ``python`` exists. The entries
    are small scripts that ``exec`` the full interpreter path: a symlink to a virtualenv's
    Python can lose the virtualenv and fall back to the base interpreter.
    """
    digest = hashlib.sha256(sys.executable.encode()).hexdigest()[:12]
    folder = Path(tempfile.gettempdir()) / f"forkpoint-python-{digest}"
    folder.mkdir(parents=True, exist_ok=True)
    script = f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'
    for name in ("python", "python3"):
        target = folder / name
        if not target.is_file() or target.read_text() != script:
            target.write_text(script)
            target.chmod(0o755)
    return str(folder)


class LocalShell:
    """Runs commands with ``/bin/sh`` in the workspace on this machine."""

    def __init__(self, root: Path, *, extra_path: Sequence[str] = ()) -> None:
        """Run commands in ``root``; ``extra_path`` folders go first on PATH."""
        self.root = root
        self.extra_path = list(extra_path)

    async def run(self, command: str, timeout: float) -> ShellResult:
        """Run ``command`` in the workspace with a minimal environment."""
        env = minimal_env()
        if self.extra_path:
            env["PATH"] = os.pathsep.join([*self.extra_path, env.get("PATH", "")])
        return await run_process(
            ["/bin/sh", "-c", command], cwd=self.root, env=env, timeout=timeout
        )


async def _run_docker(argv: Sequence[str], timeout: float) -> ShellResult:
    return await run_process(argv, cwd=None, env=None, timeout=timeout)


class DockerShell:
    """Runs commands in one locked-down container per run.

    Use as an async context manager: the container starts on enter and is removed on exit.
    """

    def __init__(
        self,
        root: Path,
        *,
        image: str = DEFAULT_IMAGE,
        runner: Callable[[Sequence[str], float], Awaitable[ShellResult]] = _run_docker,
    ) -> None:
        """Prepare a container for ``root`` (mounted at ``/workspace``)."""
        self.root = root
        self.image = image
        self.name = f"forkpoint-{uuid4().hex[:12]}"
        self._runner = runner
        self._started = False

    def start_command(self) -> list[str]:
        """The ``docker run`` command that starts the sandbox container."""
        user = [f"--user={os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
        return [
            "docker", "run", "--detach", "--rm",
            f"--name={self.name}",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=512",
            "--memory=2g",
            "--cpus=2",
            *user,
            f"--volume={self.root}:/workspace",
            "--workdir=/workspace",
            self.image,
            "sleep", "infinity",
        ]  # fmt: skip

    async def __aenter__(self) -> DockerShell:
        """Start the container."""
        result = await self._runner(self.start_command(), 120.0)
        if result.exit_code != 0:
            raise SandboxError(
                "Could not start the Docker sandbox (is Docker running?): "
                + (result.stderr.strip() or result.stdout.strip())
            )
        self._started = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Remove the container."""
        if self._started:
            await self._runner(["docker", "rm", "--force", self.name], 30.0)
            self._started = False

    async def run(self, command: str, timeout: float) -> ShellResult:
        """Run ``command`` inside the container.

        ``timeout`` runs inside the container too, because killing the local
        ``docker exec`` client would leave the command running there.
        """
        if not self._started:
            raise SandboxError("DockerShell used before the container was started")
        argv = [
            "docker", "exec", self.name,
            "timeout", "-s", "KILL", str(int(max(1, timeout))),
            "sh", "-c", command,
        ]  # fmt: skip
        result = await self._runner(argv, timeout + _KILL_GRACE_SECONDS)
        if result.exit_code == 137 and not result.timed_out:
            return ShellResult(137, result.stdout, result.stderr, timed_out=True)
        return result
