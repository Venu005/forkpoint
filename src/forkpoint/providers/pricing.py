"""Model prices and cost calculation.

Prices are USD per million tokens. Built-in prices cover current Anthropic models;
anything else (OpenAI models, custom deployments) can be priced in ``config.toml``::

    [pricing."openai:gpt-example"]
    input = 1.25
    output = 10.0
    cache_read = 0.125
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Mapping

    from forkpoint.models import Usage

_PER_TOKEN = 1 / 1_000_000
CACHE_WRITE_MULTIPLIER = 1.25  # 5-minute cache writes cost 1.25x base input


class ModelPrice(BaseModel):
    """USD per million tokens. ``cache_read`` defaults to 10% of ``input``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float | None = Field(default=None, ge=0)

    def cost(self, usage: Usage) -> float:
        """Cost of ``usage`` at this price."""
        cache_read = self.cache_read if self.cache_read is not None else self.input * 0.1
        return _PER_TOKEN * (
            usage.input_tokens * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_tokens * cache_read
            + usage.cache_write_tokens * self.input * CACHE_WRITE_MULTIPLIER
        )


# Keys are fully qualified model strings ("provider:model").
BUILTIN_PRICES: dict[str, ModelPrice] = {
    "anthropic:claude-fable-5-2": ModelPrice(input=8.0, output=40.0, cache_read=0.20),
    "anthropic:claude-opus-5-5": ModelPrice(input=4.0, output=20.0, cache_read=0.20),
    "anthropic:claude-sonnet-5-5": ModelPrice(input=2.0, output=10.0, cache_read=0.10),
    "anthropic:claude-haiku-5-5": ModelPrice(input=0.10, output=0.50),
}


def cost_usd(
    usage: Usage,
    qualified_model: str,
    overrides: Mapping[str, ModelPrice] | None = None,
) -> float | None:
    """Cost of ``usage`` for ``qualified_model``, or ``None`` when the price is unknown.

    Local models (``ollama:*``) cost nothing. ``overrides`` win over built-in prices.
    """
    if qualified_model.startswith("ollama:"):
        return 0.0
    price = (overrides or {}).get(qualified_model) or BUILTIN_PRICES.get(qualified_model)
    return price.cost(usage) if price else None
