import asyncio

from forkpoint.models import ToolCall
from forkpoint.policy import Approval, GuardedTools, Policy
from forkpoint.policy.policy import Decision
from forkpoint.tools import ToolRegistry, tool

POLICY = Policy.from_yaml(
    """
default: ask
tools:
  safe: allow
  banned: deny
  run_shell: ask
"""
)


@tool
def safe() -> str:
    """Harmless."""
    return "safe ran"


@tool
def banned() -> str:
    """Never allowed."""
    return "should not run"


@tool
async def risky(n: int = 0) -> str:
    """Needs approval."""
    return f"risky ran {n}"


@tool
def run_shell(command: str) -> str:
    """Fake shell."""
    return f"ran {command}"


class ScriptedApprover:
    def __init__(self, *answers: Approval) -> None:
        self.answers = list(answers)
        self.asked: list[ToolCall] = []
        self.active = 0
        self.max_active = 0

    async def ask(self, call: ToolCall, decision: Decision) -> Approval:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.asked.append(call)
        await asyncio.sleep(0.01)
        self.active -= 1
        return self.answers.pop(0)


def gate(approver: ScriptedApprover | None) -> GuardedTools:
    return GuardedTools(ToolRegistry([safe, banned, risky, run_shell]), POLICY, approver)


def c(name: str, **args: object) -> ToolCall:
    return ToolCall(id=name, name=name, arguments=dict(args))


async def test_allowed_calls_run_without_asking() -> None:
    approver = ScriptedApprover()
    guarded = gate(approver)
    result = await guarded.execute(c("safe"))
    assert result.content == "safe ran"
    assert approver.asked == []
    assert guarded.records[-1].outcome == "ran"
    assert [s.name for s in guarded.specs()] == ["banned", "risky", "run_shell", "safe"]


async def test_denied_calls_never_run() -> None:
    guarded = gate(ScriptedApprover())
    result = await guarded.execute(c("banned"))
    assert result.is_error
    assert result.content.startswith("Blocked by policy")
    assert "Do not retry" in result.content
    assert guarded.records[-1].outcome == "denied"


async def test_ask_yes_and_no() -> None:
    guarded = gate(ScriptedApprover(Approval.YES, Approval.NO))
    assert (await guarded.execute(c("risky"))).content == "risky ran 0"
    declined = await guarded.execute(c("risky"))
    assert declined.is_error
    assert "declined" in declined.content
    assert guarded.records[-1].outcome == "declined"


async def test_always_remembers_tool_for_the_run() -> None:
    approver = ScriptedApprover(Approval.ALWAYS)
    guarded = gate(approver)
    await guarded.execute(c("risky", n=1))
    result = await guarded.execute(c("risky", n=2))
    assert result.content == "risky ran 2"
    assert len(approver.asked) == 1


async def test_always_for_shell_covers_only_that_exact_command() -> None:
    approver = ScriptedApprover(Approval.ALWAYS, Approval.NO)
    guarded = gate(approver)
    await guarded.execute(c("run_shell", command="make test"))
    assert (await guarded.execute(c("run_shell", command="make test"))).content == "ran make test"
    other = await guarded.execute(c("run_shell", command="make clean"))
    assert other.is_error
    assert len(approver.asked) == 2


async def test_no_approver_blocks_ask_calls() -> None:
    guarded = gate(None)
    result = await guarded.execute(c("risky"))
    assert result.is_error
    assert "no one is available to approve" in result.content
    assert guarded.records[-1].outcome == "no_approver"


async def test_parallel_approvals_are_asked_one_at_a_time() -> None:
    approver = ScriptedApprover(Approval.YES, Approval.YES, Approval.YES)
    guarded = gate(approver)
    results = await asyncio.gather(*(guarded.execute(c("risky", n=i)) for i in range(3)))
    assert [r.content for r in results] == ["risky ran 0", "risky ran 1", "risky ran 2"]
    assert approver.max_active == 1


async def test_always_given_while_others_wait_skips_their_prompt() -> None:
    approver = ScriptedApprover(Approval.ALWAYS)
    guarded = gate(approver)
    results = await asyncio.gather(*(guarded.execute(c("risky", n=i)) for i in range(3)))
    assert all(not r.is_error for r in results)
    assert len(approver.asked) == 1


async def test_listener_sees_every_decision_with_approval_detail() -> None:
    seen: list[tuple[str, str, str | None]] = []
    guarded = GuardedTools(
        ToolRegistry([safe, banned, risky]),
        POLICY,
        ScriptedApprover(Approval.ALWAYS),
        listener=lambda r: seen.append((r.call.name, r.outcome, r.approval)),
    )
    await guarded.execute(c("safe"))
    await guarded.execute(c("banned"))
    await guarded.execute(c("risky", n=1))
    await guarded.execute(c("risky", n=2))
    assert seen == [
        ("safe", "ran", None),
        ("banned", "denied", None),
        ("risky", "ran", "always"),
        ("risky", "ran", "remembered"),
    ]
