"""Provider-neutral conversation types shared by the loop, providers and tools.

Providers translate to and from these types, so the agent loop never sees an SDK object.
Blocks a provider needs back verbatim (for example Anthropic thinking blocks) travel as
:class:`ProviderBlock` and are only ever sent back to the provider that produced them.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TextBlock(_Frozen):
    """Plain text from the user or the model."""

    type: Literal["text"] = "text"
    text: str


class ToolCall(_Frozen):
    """A tool invocation requested by the model.

    ``parse_error`` is set when the provider returned arguments that were not valid JSON;
    the loop reports it back to the model instead of running the tool.
    """

    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    parse_error: str | None = None


class ToolResult(_Frozen):
    """The outcome of a :class:`ToolCall`, sent back to the model."""

    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


class ProviderBlock(_Frozen):
    """An opaque block that must be returned unchanged to the provider that produced it."""

    type: Literal["provider"] = "provider"
    provider: str
    raw: dict[str, Any]


ContentBlock = Annotated[
    TextBlock | ToolCall | ToolResult | ProviderBlock,
    Field(discriminator="type"),
]


class Message(_Frozen):
    """One conversation turn."""

    role: Literal["user", "assistant"]
    content: tuple[ContentBlock, ...]

    @classmethod
    def user(cls, text: str) -> Message:
        """Build a user message holding a single text block."""
        return cls(role="user", content=(TextBlock(text=text),))

    @property
    def text(self) -> str:
        """All text blocks joined with newlines."""
        return "\n".join(b.text for b in self.content if isinstance(b, TextBlock))

    @property
    def tool_calls(self) -> tuple[ToolCall, ...]:
        """Tool calls in this message, in order."""
        return tuple(b for b in self.content if isinstance(b, ToolCall))


class ToolSpec(_Frozen):
    """What the model is told about a tool."""

    name: str
    description: str
    input_schema: dict[str, Any]


class Usage(_Frozen):
    """Token usage. ``input_tokens`` counts uncached input only."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
        )

    @property
    def total_tokens(self) -> int:
        """Every token counted, cached or not."""
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


class FinishReason(StrEnum):
    """Why one model response ended, normalised across providers."""

    END_TURN = "end_turn"
    TOOL_USE = "tool_use"
    MAX_TOKENS = "max_tokens"
    REFUSAL = "refusal"
    PAUSE = "pause"
    OTHER = "other"


class ProviderResponse(_Frozen):
    """A normalised model response."""

    message: Message
    finish_reason: FinishReason
    usage: Usage
    model: str
    raw_finish_reason: str | None = None


class GenerationConfig(_Frozen):
    """Per-request generation settings.

    ``model`` is the bare provider model id (no ``provider:`` prefix).
    ``effort`` is passed to providers that support it and ignored by the rest.
    """

    model: str
    max_tokens: int = Field(default=16_000, gt=0)
    system: str | None = None
    effort: Effort | None = "high"


class StopReason(StrEnum):
    """Why a whole run ended."""

    COMPLETED = "completed"
    MAX_STEPS = "max_steps"
    MAX_TOKENS = "max_tokens"
    MAX_COST = "max_cost"
    MAX_TIME = "max_time"
    TOKEN_BUDGET = "token_budget"  # noqa: S105 - not a secret
    REFUSAL = "refusal"
    ERROR = "error"


class RunResult(_Frozen):
    """The outcome of one agent run."""

    stop_reason: StopReason
    final_text: str
    steps: int
    usage: Usage
    cost_usd: float | None
    messages: tuple[Message, ...]
    error: str | None = None
