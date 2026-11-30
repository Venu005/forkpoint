from pathlib import Path

import pytest

from forkpoint.config import DEFAULT_MODEL, ConfigError, load_settings


def write_config(home: Path, text: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(text)


def test_defaults_without_file(forkpoint_home: Path) -> None:
    settings = load_settings()
    assert settings.home == forkpoint_home
    assert settings.default_model == DEFAULT_MODEL == "claude-opus-5-5"
    assert settings.ollama_host == "http://localhost:11434"
    assert settings.anthropic_api_key is None
    assert settings.openai_api_key is None


def test_toml_values_loaded(forkpoint_home: Path) -> None:
    write_config(
        forkpoint_home,
        'default_model = "gpt-test"\nollama_host = "http://gpu-box:11434"\n',
    )
    settings = load_settings()
    assert settings.default_model == "gpt-test"
    assert settings.ollama_host == "http://gpu-box:11434"


def test_env_overrides_toml(forkpoint_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(forkpoint_home, 'default_model = "from-file"\nollama_host = "http://file:1"\n')
    monkeypatch.setenv("FORKPOINT_DEFAULT_MODEL", "from-env")
    monkeypatch.setenv("OLLAMA_HOST", "http://env:2")
    settings = load_settings()
    assert settings.default_model == "from-env"
    assert settings.ollama_host == "http://env:2"


def test_forkpoint_home_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "elsewhere"
    write_config(other, 'default_model = "elsewhere-model"\n')
    monkeypatch.setenv("FORKPOINT_HOME", str(other))
    settings = load_settings()
    assert settings.home == other
    assert settings.default_model == "elsewhere-model"


def test_api_keys_from_standard_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-123")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test-456")
    settings = load_settings()
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-ant-test-123"
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "sk-openai-test-456"


def test_secrets_hidden_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-super-secret")
    settings = load_settings()
    assert "sk-ant-super-secret" not in repr(settings)
    assert "sk-ant-super-secret" not in str(settings)


def test_malformed_toml_raises_config_error(forkpoint_home: Path) -> None:
    write_config(forkpoint_home, "default_model = \n")
    with pytest.raises(ConfigError, match=r"config\.toml"):
        load_settings()


def test_wrong_type_raises_config_error(forkpoint_home: Path) -> None:
    write_config(forkpoint_home, "default_model = 42\n")
    with pytest.raises(ConfigError):
        load_settings()


def test_pricing_overrides_from_toml(forkpoint_home: Path) -> None:
    write_config(forkpoint_home, '[pricing."openai:gpt-x"]\ninput = 1.0\noutput = 2.0\n')
    settings = load_settings()
    assert settings.pricing["openai:gpt-x"].output == 2.0
