"""Comparing two runs step by step: where did they go different ways?"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from forkpoint.models import TextBlock, ToolCall
from forkpoint.replay.cassette import Cassette, CassetteStep

if TYPE_CHECKING:
    from collections.abc import Sequence

    from forkpoint.record.events import Event

_TEXT_PREVIEW = 80


@dataclass(frozen=True)
class StepAction:
    """What the model did in one step, in a comparable form."""

    calls: tuple[tuple[str, str], ...]  # (tool name, canonical arguments)
    text: str
    errors: int  # how many of the step's tool results were errors
    failed: bool = False  # the model call itself failed

    def describe(self) -> str:
        """Short human description."""
        if self.failed:
            return "model call failed"
        parts = [f"{name}({args})" for name, args in self.calls]
        if self.text and not self.calls:
            flat = " ".join(self.text.split())
            parts.append(
                "reply: " + (flat if len(flat) <= _TEXT_PREVIEW else flat[:_TEXT_PREVIEW] + "…")
            )
        if self.errors:
            parts.append(f"[{self.errors} error result(s)]")
        return ", ".join(parts) or "(nothing)"

    def same_as(self, other: StepAction) -> bool:
        """Same tool calls with the same arguments, same text, same failure."""
        return (self.calls, self.text, self.failed) == (other.calls, other.text, other.failed)


def _action(step: CassetteStep) -> StepAction:
    if step.response is None:
        return StepAction(calls=(), text="", errors=0, failed=True)
    calls = tuple(
        (block.name, json.dumps(block.arguments, sort_keys=True, ensure_ascii=False))
        for block in step.response.message.content
        if isinstance(block, ToolCall)
    )
    text = "\n".join(
        block.text for block in step.response.message.content if isinstance(block, TextBlock)
    )
    errors = sum(1 for result in step.tool_results.values() if result.is_error)
    return StepAction(calls=calls, text=text, errors=errors)


@dataclass(frozen=True)
class StepComparison:
    """One aligned step."""

    step: int
    a: StepAction | None
    b: StepAction | None

    @property
    def same(self) -> bool:
        """Both runs did the same thing at this step."""
        return self.a is not None and self.b is not None and self.a.same_as(self.b)


@dataclass(frozen=True)
class Outcome:
    """How a run ended."""

    stop: str | None
    steps: int
    tokens: int
    cost_usd: float | None
    duration_s: float | None


@dataclass(frozen=True)
class RunDiff:
    """The comparison of two runs."""

    a_id: str
    b_id: str
    steps: list[StepComparison]
    a: Outcome
    b: Outcome
    related: str | None  # e.g. "b is a fork of a at step 3"

    @property
    def first_divergence(self) -> int | None:
        """The first step where the runs differ, or ``None`` if they never do."""
        return next((s.step for s in self.steps if not s.same), None)


def _outcome(cassette: Cassette) -> Outcome:
    end: dict[str, Any] = cassette.end or {}
    usage = end.get("usage") or {}
    tokens = sum(int(usage.get(k, 0)) for k in usage)
    return Outcome(
        stop=cassette.recorded_stop,
        steps=len(cassette.steps),
        tokens=tokens,
        cost_usd=end.get("cost_usd"),
        duration_s=end.get("duration_s"),
    )


def _relation(a: Cassette, b: Cassette) -> str | None:
    for child, parent, label in ((b, a, "b"), (a, b, "a")):
        if child.start.get("parent_run_id") == parent.run_id:
            return f"{label} is a fork of the other at step {child.start.get('fork_step')}"
    return None


def diff_runs(a_events: Sequence[Event], b_events: Sequence[Event]) -> RunDiff:
    """Align two runs by step and compare what the model did at each step."""
    a, b = Cassette.from_events(a_events), Cassette.from_events(b_events)
    length = max(len(a.steps), len(b.steps))
    steps = [
        StepComparison(
            step=index + 1,
            a=_action(a.steps[index]) if index < len(a.steps) else None,
            b=_action(b.steps[index]) if index < len(b.steps) else None,
        )
        for index in range(length)
    ]
    return RunDiff(
        a_id=a.run_id,
        b_id=b.run_id,
        steps=steps,
        a=_outcome(a),
        b=_outcome(b),
        related=_relation(a, b),
    )
