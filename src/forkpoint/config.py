"""Settings for Forkpoint.

Precedence (highest first): environment variables, then ``$FORKPOINT_HOME/config.toml``,
then defaults. ``FORKPOINT_HOME`` defaults to ``~/.forkpoint``.

Provider credentials use their standard names (``ANTHROPIC_API_KEY``, ``OPENAI_API_KEY``,
``OLLAMA_HOST``); Forkpoint's own settings use the ``FORKPOINT_`` prefix.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from forkpoint.errors import ConfigError
from forkpoint.providers.pricing import ModelPrice

if TYPE_CHECKING:
    from pydantic.fields import FieldInfo

__all__ = [
    "CONFIG_FILENAME",
    "DEFAULT_JUDGE_MODEL",
    "DEFAULT_MODEL",
    "ConfigError",
    "Settings",
    "load_settings",
]

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_JUDGE_MODEL = "claude-opus-5-5"  # grades llm_judge checks in evals
CONFIG_FILENAME = "config.toml"


def forkpoint_home() -> Path:
    """Directory holding Forkpoint's config and data."""
    return Path(os.environ.get("FORKPOINT_HOME", "~/.forkpoint")).expanduser()


class _TomlFileSource(PydanticBaseSettingsSource):
    """Reads ``$FORKPOINT_HOME/config.toml`` at load time; missing file means no values."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False  # unused: __call__ returns the whole mapping

    def __call__(self) -> dict[str, Any]:
        path = forkpoint_home() / CONFIG_FILENAME
        if not path.is_file():
            return {}
        try:
            return tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path} is not valid TOML: {exc}") from exc


class Settings(BaseSettings):
    """Forkpoint settings. See ``ARCHITECTURE.md`` for every key and its env var."""

    model_config = SettingsConfigDict(
        env_prefix="FORKPOINT_",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    home: Path = Field(default_factory=forkpoint_home)
    default_model: str = DEFAULT_MODEL
    judge_model: str = DEFAULT_JUDGE_MODEL
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="anthropic_api_key")
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="openai_api_key")
    ollama_host: str = Field(default="http://localhost:11434", validation_alias="ollama_host")
    pricing: dict[str, ModelPrice] = Field(default_factory=dict)
    otel_endpoint: str | None = None  # e.g. http://localhost:4318; exports every recorded run
    otel_headers: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Order sources: explicit arguments, then env vars, then ``config.toml``."""
        return (init_settings, env_settings, _TomlFileSource(settings_cls))


def load_settings() -> Settings:
    """Load settings, turning every failure into a :class:`ConfigError`."""
    try:
        return Settings()
    except ValidationError as exc:
        path = forkpoint_home() / CONFIG_FILENAME
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"invalid settings (env or {path}): {problems}") from exc
