"""Forking a recorded run: same history up to step N, then live with changes.

Steps before N are replayed from the recording (no model calls, no tool execution). The
workspace is restored to the snapshot taken just before step N, so the live part sees the
same files the original run saw at that point.
"""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from forkpoint.errors import ForkpointError
from forkpoint.policy.policy import Policy
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import local_path
from forkpoint.replay.cassette import Cassette, CassetteProvider, CassetteTools
from forkpoint.replay.snapshot import WorkspaceSnapshots
from forkpoint.sandbox.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from forkpoint.loop import LoopObserver, RunConfig
    from forkpoint.models import RunResult
    from forkpoint.policy.gate import GuardedTools
    from forkpoint.providers.base import Provider
    from forkpoint.providers.pricing import ModelPrice
    from forkpoint.record.redact import Redactor
    from forkpoint.record.store import RunStore


class ForkError(ForkpointError):
    """The run can't be forked as requested."""


@dataclass(frozen=True)
class ForkOverrides:
    """What to change in the forked run. ``None`` keeps the original value."""

    model: str | None = None
    system: str | None = None
    policy: Policy | None = None
    max_steps: int | None = None


@dataclass(frozen=True)
class ForkPlan:
    """A validated fork: the source run, the step, and the settings to use."""

    cassette: Cassette
    at: int
    config: RunConfig
    policy: Policy | None


def resolve_source(store: RunStore, ref: str, at: int) -> Cassette:
    """The run whose recording holds real snapshots for step ``at``.

    A fork only replays its early steps, so their files never changed. Forking a fork
    before its own fork point is the same as forking its parent there.
    """
    cassette = Cassette.from_events(store.read_events(ref))
    while True:
        parent = cassette.start.get("parent_run_id")
        fork_step = cassette.start.get("fork_step")
        if not parent or fork_step is None or at >= int(fork_step):
            return cassette
        cassette = Cassette.from_events(store.read_events(str(parent)))


def plan_fork(cassette: Cassette, at: int, overrides: ForkOverrides) -> ForkPlan:
    """Check that ``at`` is a valid fork point and work out the new settings.

    Raises:
        ForkError: ``at`` is outside the recorded steps.
    """
    steps = len(cassette.steps)
    if not 1 <= at <= steps:
        raise ForkError(f"run {cassette.run_id} has steps 1..{steps}; can't fork at step {at}")
    updates: dict[str, object] = {}
    if overrides.model is not None:
        updates["model"] = overrides.model
    if overrides.system is not None:
        updates["system"] = overrides.system
    if overrides.max_steps is not None:
        updates["max_steps"] = overrides.max_steps
    config = cassette.config.model_copy(update=updates)
    recorded_policy = cassette.start.get("policy")
    policy = overrides.policy or (
        Policy.model_validate(recorded_policy) if recorded_policy else None
    )
    return ForkPlan(cassette=cassette, at=at, config=config, policy=policy)


def _copy_original(plan: ForkPlan, dest_root: Path) -> tuple[Path, Path, str] | None:
    """Validate the run's workspace and copy it; returns ``(original, copy, snapshot)``.

    Returns ``None`` for runs without a workspace (demo-tool runs).

    Raises:
        ForkError: The run's files can't be restored.
    """
    start = plan.cassette.start
    if not start.get("workspace"):
        return None
    if start.get("sandbox") == "none":
        raise ForkError(
            "the run used --sandbox none (worked in place), so its files can't be restored"
        )
    snapshot = plan.cassette.steps[plan.at - 1].snapshot
    if not start.get("snapshots") or snapshot is None:
        raise ForkError("the run has no workspace snapshots (git was unavailable when it ran)")
    original = local_path(str(start["workspace"]))
    if not original.is_dir():
        raise ForkError(f"the run's workspace {original} no longer exists")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    target = dest_root / f"{stamp}-{uuid4().hex[:8]}" / original.name
    shutil.copytree(original, target, symlinks=True)
    return original, target, snapshot


async def restore_workspace(store: RunStore, plan: ForkPlan, dest_root: Path) -> Workspace | None:
    """Create a fresh workspace holding the files as they were before step ``plan.at``.

    Returns ``None`` for runs without a workspace (demo-tool runs).

    Raises:
        ForkError: The run's files can't be restored.
    """
    copied = await asyncio.to_thread(_copy_original, plan, dest_root)  # file copy off the loop
    if copied is None:
        return None
    original, target, snapshot = copied
    snaps = WorkspaceSnapshots(original, store.snapshot_dir(plan.cassette.run_id))
    await snaps.restore_into(snapshot, target)
    return Workspace(target, is_copy=True)


async def run_fork(
    plan: ForkPlan,
    *,
    store: RunStore,
    provider: Provider,
    tools: GuardedTools,
    redactor: Redactor,
    workspace: Workspace | None,
    pricing: Mapping[str, ModelPrice] | None = None,
    observer: LoopObserver | None = None,
) -> tuple[str, RunResult]:
    """Run the fork and record it as a new run linked to its parent."""
    cassette_provider = CassetteProvider(
        plan.cassette, verify=False, live=provider, live_from=plan.at
    )
    cassette_tools = CassetteTools(cassette_provider, live=tools)
    return await run_recorded(
        plan.cassette.task,
        plan.config,
        cassette_provider,
        cassette_tools,
        store=store,
        redactor=redactor,
        gate=tools,
        policy=plan.policy,
        pricing=pricing,
        observer=observer,
        compaction_decider=cassette_provider.decide_compaction,
        repo=plan.cassette.start.get("repo"),
        sandbox=plan.cassette.start.get("sandbox") if workspace else None,
        workspace=str(workspace.root) if workspace else None,
        snapshot_root=workspace.root if workspace else None,
        parent_run_id=plan.cassette.run_id,
        fork_step=plan.at,
    )
