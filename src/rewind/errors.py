"""Exception hierarchy. Every error Rewind raises on purpose derives from :class:`RewindError`."""

from __future__ import annotations


class RewindError(Exception):
    """Base class for all Rewind errors."""


class ConfigError(RewindError):
    """Configuration could not be loaded or is invalid."""


class ProviderError(RewindError):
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


class UnknownModelError(RewindError):
    """A model string could not be routed to a provider."""


class ToolError(RewindError):
    """A tool could not do what was asked; the message is shown to the model as-is."""
