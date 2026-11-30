"""Exception hierarchy.

Every error Forkpoint raises on purpose derives from :class:`ForkpointError`.
"""

from __future__ import annotations


class ForkpointError(Exception):
    """Base class for all Forkpoint errors."""


class ConfigError(ForkpointError):
    """Configuration could not be loaded or is invalid."""


class ProviderError(ForkpointError):
    """An LLM provider call failed after the SDK's own retries.

    Attributes:
        provider: Provider name, e.g. ``"anthropic"``.
        retryable: Whether retrying later could succeed (rate limits, 5xx, network).
        status_code: HTTP status, when the failure came from an HTTP response.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        retryable: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.retryable = retryable
        self.status_code = status_code


class UnknownModelError(ForkpointError):
    """A model string could not be routed to a provider."""


class ToolError(ForkpointError):
    """A tool could not do what was asked; the message is shown to the model as-is."""
