# M2 Tools, Sandbox, Guardrails Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The agent can work on a real repo, safely: file and shell tools, a sandbox, a policy engine with human approval, and budgets.

**Architecture:** A `Workspace` (root dir + path confinement) is created by `prepare_workspace()` in `none` / `workdir` / `docker` mode. Workspace tools are built per run by `workspace_tools(ws, shell)`. A `GuardedTools` executor sits between the loop and the `ToolRegistry`: every call is checked against a `Policy` (allow / ask / deny), `ask` goes to an `Approver`, and denials come back to the model as error results. Budgets are enforced by the loop.

**Tech Stack:** Python ≥3.12, Pydantic v2, PyYAML, asyncio subprocesses, Docker CLI (optional).

**Spec:** [../../specs/2026-11-30-forkpoint-design.md](../../specs/2026-11-30-forkpoint-design.md) §5.4–5.5, tasks M2.1–M2.10 in [../../tasks.md](../../tasks.md)

## Global Constraints
- The sandbox is the security boundary; the shell denylist is a guardrail against mistakes and is documented as such.
- Shell commands never see the user's API keys (minimal environment).
- Tool problems never raise into the loop; they become error results.
- Default sandbox for `--repo` is `workdir`; the original repo is never modified in that mode.
- Default tool output limit: 20,000 characters (head + tail kept).

## Review Focus
1. Path escapes: `../x`, absolute paths, symlinks pointing outside the workspace → rejected.
2. Chained shell commands: `ls && git push` must be denied even though `ls` is allowed.
3. Unparsable shell input (unbalanced quotes) → treated as `ask`, never auto-allowed.
4. Parallel tool calls that all need approval → prompts shown one at a time.
5. A hung shell command or slow model → stopped by its timeout / the wall-clock budget, child processes killed.

---

### Task 1: Workspace + workdir sandbox
**Files:** `src/forkpoint/sandbox/workspace.py`, `tests/sandbox/test_workspace.py`
**Produces:** `Workspace(root: Path)` with `resolve(path: str) -> Path` raising `PathEscapeError`; `prepare_workspace(repo: Path, mode: SandboxMode, dest_root: Path) -> Workspace`; `SandboxMode = Literal["none", "workdir", "docker"]`.

### Task 2: Shell runners
**Files:** `src/forkpoint/sandbox/shell.py`, `tests/sandbox/test_shell.py`
**Produces:** `ShellResult(exit_code, stdout, stderr, timed_out)`; `ShellRunner` protocol `async run(command: str, timeout: float) -> ShellResult`; `LocalShell(root)`; `DockerShell(root, image)` as an async context manager (one container per run, `docker exec` per command, `--network none`).

### Task 3: Workspace tools + truncation
**Files:** `src/forkpoint/tools/workspace.py`, `src/forkpoint/tools/registry.py`, `tests/tools/test_workspace_tools.py`
**Produces:** `workspace_tools(ws: Workspace, shell: ShellRunner) -> list[Tool]` with `read_file`, `write_file`, `edit_file`, `list_dir`, `grep`, `run_shell`; `ToolRegistry(max_output_chars=20_000)`.

### Task 4: Policy + approval gate
**Files:** `src/forkpoint/policy/policy.py`, `src/forkpoint/policy/gate.py`, `src/forkpoint/policy/default_policy.yaml`, tests.
**Produces:** `Policy.load(path) / Policy.builtin()`, `Policy.decide(call: ToolCall) -> Decision(action, reason)`; `Approver` protocol; `GuardedTools(registry, policy, approver)` implementing `ToolExecutor` (`specs()`, `execute(call)`).

### Task 5: Budgets
**Files:** `src/forkpoint/loop.py`, `src/forkpoint/models.py`, `tests/test_loop.py`
**Produces:** `RunConfig.max_cost_usd / max_wall_seconds / max_total_tokens`; `StopReason.MAX_COST / MAX_TIME / TOKEN_BUDGET`.

### Task 6: Prompt, CLI, demo repo
**Files:** `src/forkpoint/prompts/coding_v1.md`, `src/forkpoint/cli.py`, `examples/demo-repo/`, tests.
**Produces:** `forkpoint run TASK --repo PATH --sandbox MODE --policy FILE --max-cost USD --max-time S`.

**Dropped from the original task list:** the `finish(summary)` tool. Ending the turn already signals completion, and the final message is the summary.
