"""Compaction: replace older turns with a summary when the context gets too big.

The shape follows what current Claude models require for edited histories: the summary
replaces every older turn, and the turns that are kept have their provider-specific blocks
(e.g. thinking) removed, so no reasoning from before the edit is ever sent again. From then
on the conversation is append-only, which keeps new reasoning blocks valid. Compaction
only runs between steps, never in the middle of a tool round.
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from forkpoint.context.window import estimate_tokens
from forkpoint.models import Message, ProviderBlock, TextBlock, ToolCall, ToolResult

if TYPE_CHECKING:
    from collections.abc import Sequence

    from forkpoint.models import GenerationConfig, Usage
    from forkpoint.providers.base import Provider

# Set while the summary request runs, so the recorder and replay can tell it apart from
# a normal loop step.
COMPACTION_CALL: ContextVar[bool] = ContextVar("forkpoint_compaction_call", default=False)

SUMMARY_SYSTEM = (
    "You summarize the work an AI agent has done on a task so far, so it can continue "
    "after older messages are removed. Keep: the goal and constraints; what was tried and "
    "what happened (files read or changed, commands run and their results, errors); "
    "decisions and their reasons; what is left to do. Keep exact file paths, names, numbers "
    "and error messages. Be concise and don't invent anything."
)
SUMMARY_MAX_TOKENS = 8_000
SUMMARY_TAG = "summary_of_earlier_work"
_RESULT_HEAD_LINES = 40
_RESULT_TAIL_LINES = 10
_MAX_LINE_CHARS = 500


@dataclass(frozen=True)
class CompactionResult:
    """What a compaction did."""

    messages: list[Message]
    summary: str
    before_tokens: int
    after_tokens: int
    removed_messages: int
    kept_messages: int
    usage: Usage


def _clip_lines(text: str) -> str:
    # Line-based so that redaction (which shortens secrets on a line) doesn't move the cut.
    lines = [line[:_MAX_LINE_CHARS] for line in text.splitlines()]
    if len(lines) <= _RESULT_HEAD_LINES + _RESULT_TAIL_LINES:
        return "\n".join(lines)
    omitted = len(lines) - _RESULT_HEAD_LINES - _RESULT_TAIL_LINES
    return "\n".join(
        [
            *lines[:_RESULT_HEAD_LINES],
            f"[... {omitted} lines omitted ...]",
            *lines[-_RESULT_TAIL_LINES:],
        ]
    )


def render_transcript(messages: Sequence[Message]) -> str:
    """Plain-text transcript of ``messages`` for the summarizer."""
    parts: list[str] = []
    for message in messages:
        for block in message.content:
            if isinstance(block, TextBlock):
                parts.append(f"[{message.role}] {block.text}")
            elif isinstance(block, ToolCall):
                parts.append(
                    f"[tool call] {block.name}({json.dumps(block.arguments, sort_keys=True)})"
                )
            elif isinstance(block, ToolResult):
                label = "tool error" if block.is_error else "tool result"
                parts.append(f"[{label}] {_clip_lines(block.content)}")
    return "\n\n".join(parts)


def split_point(messages: Sequence[Message], keep_turns: int) -> int | None:
    """Index where the kept tail starts (an assistant turn), or ``None`` if nothing to drop."""
    assistant_turns = [i for i, m in enumerate(messages) if m.role == "assistant"]
    if len(assistant_turns) <= keep_turns:
        return None
    cut = assistant_turns[-keep_turns] if keep_turns > 0 else len(messages)
    return cut if cut > 1 else None


def _without_provider_blocks(message: Message) -> Message | None:
    kept = tuple(b for b in message.content if not isinstance(b, ProviderBlock))
    if not kept:
        return None
    return (
        message if len(kept) == len(message.content) else Message(role=message.role, content=kept)
    )


async def compact(
    messages: Sequence[Message],
    *,
    provider: Provider,
    generation: GenerationConfig,
    keep_turns: int,
    before_tokens: int,
) -> CompactionResult | None:
    """Summarize everything except the task and the last ``keep_turns`` assistant turns.

    Returns ``None`` when there is nothing old enough to summarize.

    Raises:
        ProviderError: The summary request failed.
    """
    cut = split_point(messages, keep_turns)
    if cut is None:
        return None
    first = messages[0]
    task_block = first.content[0]
    earlier_summaries = (
        Message(role="user", content=first.content[1:]) if len(first.content) > 1 else None
    )
    older = [*([earlier_summaries] if earlier_summaries else []), *messages[1:cut]]
    task_text = task_block.text if isinstance(task_block, TextBlock) else ""

    request = [
        Message.user(
            f"Task:\n{task_text}\n\nWork so far:\n{render_transcript(older)}\n\n"
            "Write the summary now."
        )
    ]
    config = generation.model_copy(
        update={"system": SUMMARY_SYSTEM, "max_tokens": SUMMARY_MAX_TOKENS}
    )
    token = COMPACTION_CALL.set(True)
    try:
        response = await provider.complete(request, [], config)
    finally:
        COMPACTION_CALL.reset(token)

    summary = response.message.text.strip() or "(the summarizer returned nothing)"
    head = Message(
        role="user",
        content=(
            task_block,
            TextBlock(
                text=f"<{SUMMARY_TAG}>\n{summary}\n</{SUMMARY_TAG}>\n"
                "Older messages were replaced by this summary. Continue the task."
            ),
        ),
    )
    tail = [m for m in (_without_provider_blocks(m) for m in messages[cut:]) if m is not None]
    new_messages = [head, *tail]
    return CompactionResult(
        messages=new_messages,
        summary=summary,
        before_tokens=before_tokens,
        after_tokens=estimate_tokens(new_messages),
        removed_messages=cut - 1,
        kept_messages=len(tail),
        usage=response.usage,
    )
