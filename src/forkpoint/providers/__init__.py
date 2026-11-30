"""Model providers and routing from a model string to a provider.

Model strings are ``provider:model`` (``openai:gpt-example``, ``ollama:llama3.2``,
``anthropic:claude-opus-5-5``). A bare ``claude-*`` id is shorthand for Anthropic.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from forkpoint.errors import UnknownModelError
from forkpoint.providers.base import Provider

if TYPE_CHECKING:
    from forkpoint.config import Settings

__all__ = ["PROVIDERS", "ModelRef", "Provider", "create_provider", "parse_model"]

PROVIDERS = ("anthropic", "openai", "ollama")


class ModelRef(NamedTuple):
    """A model string split into provider and provider-specific model id."""

    provider: str
    model: str

    @property
    def qualified(self) -> str:
        """``provider:model`` form, used as the key for prices."""
        return f"{self.provider}:{self.model}"


def parse_model(model: str) -> ModelRef:
    """Split ``provider:model``; bare ``claude-*`` ids route to Anthropic.

    Raises:
        UnknownModelError: The provider is unknown or missing.
    """
    provider, sep, name = model.partition(":")
    if sep:
        if provider not in PROVIDERS or not name:
            raise UnknownModelError(
                f"Unknown model {model!r}. Use one of: "
                + ", ".join(f"{p}:<model>" for p in PROVIDERS)
            )
        return ModelRef(provider, name)
    if model.startswith("claude-"):
        return ModelRef("anthropic", model)
    raise UnknownModelError(
        f"Can't tell which provider serves {model!r}. "
        f"Prefix it, e.g. 'openai:{model}' or 'ollama:{model}'."
    )


def create_provider(ref: ModelRef, settings: Settings) -> Provider:
    """Instantiate the provider for ``ref`` using credentials from ``settings``."""
    if ref.provider == "anthropic":
        from forkpoint.providers.anthropic import AnthropicProvider  # noqa: PLC0415

        key = settings.anthropic_api_key
        return AnthropicProvider(api_key=key.get_secret_value() if key else None)
    if ref.provider == "openai":
        from forkpoint.providers.openai import OpenAIProvider  # noqa: PLC0415

        key = settings.openai_api_key
        return OpenAIProvider(api_key=key.get_secret_value() if key else None)
    from forkpoint.providers.openai import OllamaProvider  # noqa: PLC0415

    return OllamaProvider(host=settings.ollama_host)
