"""Enforces the policy between the agent loop and the tools."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from forkpoint.models import ToolResult

if TYPE_CHECKING:
    from collections.abc import Callable

    from forkpoint.models import ToolCall, ToolSpec
    from forkpoint.policy.policy import Decision, Policy
    from forkpoint.tools.registry import ToolRegistry


class Approval(StrEnum):
    """A human's answer to an approval request."""

    YES = "yes"
    NO = "no"
    ALWAYS = "always"


class Approver(Protocol):
    """Asks a human whether a tool call may run."""

    async def ask(self, call: ToolCall, decision: Decision) -> Approval:
        """Return the human's answer for ``call``."""
        ...


@dataclass(frozen=True)
class GateRecord:
    """What happened to one tool call at the gate.

    ``outcome`` is ``ran``, ``denied``, ``declined`` or ``no_approver``. ``approval`` says
    how an ``ask`` was settled: ``yes``, ``no``, ``always``, ``remembered`` (an earlier
    "always"), or ``None`` when no approval was needed or possible.
    """

    call: ToolCall
    decision: Decision
    outcome: str
    approval: str | None = None


def _approval_key(call: ToolCall) -> tuple[str, str]:
    """What an "always" answer covers: the exact command for shells, else the whole tool."""
    command = call.arguments.get("command")
    if call.name == "run_shell" and isinstance(command, str):
        return (call.name, command)
    return (call.name, "")


class GuardedTools:
    """A tool executor that checks every call against a :class:`Policy` first.

    Denied and declined calls return error results that tell the model what happened,
    so it can change approach instead of retrying blindly. Every decision is kept in
    :attr:`records` and passed to :attr:`listener` (the recorder uses this).
    """

    def __init__(
        self,
        registry: ToolRegistry,
        policy: Policy,
        approver: Approver | None = None,
        *,
        listener: Callable[[GateRecord], None] | None = None,
    ) -> None:
        """Guard ``registry`` with ``policy``; ``approver=None`` means non-interactive."""
        self.registry = registry
        self.policy = policy
        self.approver = approver
        self.listener = listener
        self.records: list[GateRecord] = []
        self._always: set[tuple[str, str]] = set()
        self._ask_lock = asyncio.Lock()  # one approval prompt at a time

    def specs(self) -> list[ToolSpec]:
        """The specs of the wrapped tools."""
        return self.registry.specs()

    def _record(self, record: GateRecord) -> None:
        self.records.append(record)
        if self.listener is not None:
            self.listener(record)

    def _blocked(self, record: GateRecord, text: str) -> ToolResult:
        self._record(record)
        return ToolResult(tool_call_id=record.call.id, content=text, is_error=True)

    async def execute(self, call: ToolCall) -> ToolResult:
        """Check ``call`` against the policy, ask if needed, then run it."""
        decision = self.policy.decide(call)
        if decision.action == "deny":
            return self._blocked(
                GateRecord(call, decision, "denied"),
                f"Blocked by policy: {decision.reason}. Do not retry this call; "
                "find another way or explain to the user what you need.",
            )
        approval: str | None = None
        if decision.action == "ask":
            approval = await self._approval(call, decision)
            if approval is None:
                return self._blocked(
                    GateRecord(call, decision, "no_approver"),
                    f"Not run: {decision.reason}, and no one is available to approve it.",
                )
            if approval == Approval.NO:
                return self._blocked(
                    GateRecord(call, decision, "declined", approval),
                    "The user declined this tool call. Do not retry it.",
                )
        self._record(GateRecord(call, decision, "ran", approval))
        return await self.registry.execute(call)

    async def _approval(self, call: ToolCall, decision: Decision) -> str | None:
        key = _approval_key(call)
        if key in self._always:
            return "remembered"
        if self.approver is None:
            return None
        async with self._ask_lock:
            if key in self._always:  # approved while we were waiting
                return "remembered"
            answer = await self.approver.ask(call, decision)
        if answer is Approval.ALWAYS:
            self._always.add(key)
        return answer.value
