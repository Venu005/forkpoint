from collections.abc import Iterator
from pathlib import Path

import pytest

_ENV_VARS = (
    "REWIND_HOME",
    "REWIND_DEFAULT_MODEL",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OLLAMA_HOST",
)


@pytest.fixture(autouse=True)
def rewind_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Isolate every test from the real ~/.rewind and the developer's API keys."""
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "rewind-home"
    monkeypatch.setenv("REWIND_HOME", str(home))
    yield home
