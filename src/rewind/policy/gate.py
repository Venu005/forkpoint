"""Enforces the policy between the agent loop and the tools."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from rewind.models import ToolResult

if TYPE_CHECKING:
    from rewind.models import ToolCall, ToolSpec
    from rewind.policy.policy import Decision, Policy
    from rewind.tools.registry import ToolRegistry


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
    """What happened to one tool call at the gate (kept for the recorder in M3)."""

    call: ToolCall
    decision: Decision
    outcome: str  # "ran", "denied", "declined", "no_approver"


def _approval_key(call: ToolCall) -> tuple[str, str]:
    """What an "always" answer covers: the exact command for shells, else the whole tool."""
    command = call.arguments.get("command")
    if call.name == "run_shell" and isinstance(command, str):
        return (call.name, command)
    return (call.name, "")


class GuardedTools:
    """A tool executor that checks every call against a :class:`Policy` first.

    Denied and declined calls return error results that tell the model what happened,
    so it can change approach instead of retrying blindly.
    """

    def __init__(
        self, registry: ToolRegistry, policy: Policy, approver: Approver | None = None
    ) -> None:
        """Guard ``registry`` with ``policy``; ``approver=None`` means non-interactive."""
        self.registry = registry
        self.policy = policy
        self.approver = approver
        self.records: list[GateRecord] = []
        self._always: set[tuple[str, str]] = set()
        self._ask_lock = asyncio.Lock()  # one approval prompt at a time

    def specs(self) -> list[ToolSpec]:
        """The specs of the wrapped tools."""
        return self.registry.specs()

    def _blocked(self, call: ToolCall, decision: Decision, outcome: str, text: str) -> ToolResult:
        self.records.append(GateRecord(call, decision, outcome))
        return ToolResult(tool_call_id=call.id, content=text, is_error=True)

    async def execute(self, call: ToolCall) -> ToolResult:
        """Check ``call`` against the policy, ask if needed, then run it."""
        decision = self.policy.decide(call)
        if decision.action == "deny":
            return self._blocked(
                call,
                decision,
                "denied",
                f"Blocked by policy: {decision.reason}. Do not retry this call; "
                "find another way or explain to the user what you need.",
            )
        if decision.action == "ask" and not await self._approved(call, decision):
            if self.approver is None:
                return self._blocked(
                    call,
                    decision,
                    "no_approver",
                    f"Not run: {decision.reason}, and no one is available to approve it.",
                )
            return self._blocked(
                call, decision, "declined", "The user declined this tool call. Do not retry it."
            )
        self.records.append(GateRecord(call, decision, "ran"))
        return await self.registry.execute(call)

    async def _approved(self, call: ToolCall, decision: Decision) -> bool:
        key = _approval_key(call)
        if key in self._always:
            return True
        if self.approver is None:
            return False
        async with self._ask_lock:
            if key in self._always:  # approved while we were waiting
                return True
            answer = await self.approver.ask(call, decision)
        if answer is Approval.ALWAYS:
            self._always.add(key)
        return answer is not Approval.NO
