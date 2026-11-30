import os
from pathlib import Path

import pytest

# Captured before any test runs, so opt-in live tests can still see real API keys.
_REAL_ENV = dict(os.environ)

_ENV_VARS = (
    "FORKPOINT_HOME",
    "FORKPOINT_DEFAULT_MODEL",
    "FORKPOINT_JUDGE_MODEL",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OLLAMA_HOST",
)


@pytest.fixture(autouse=True)
def forkpoint_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate every test from the real ~/.forkpoint and the developer's API keys."""
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "forkpoint-home"
    monkeypatch.setenv("FORKPOINT_HOME", str(home))
    return home


@pytest.fixture
def real_env() -> dict[str, str]:
    """The environment as it was before test isolation removed API keys."""
    return _REAL_ENV
