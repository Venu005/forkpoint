# M4 Replay, Fork, Diff Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replay a recorded run exactly with zero model calls, fork it from any step (files included) with changes, and diff two runs.

**Architecture:** A `Cassette` is rebuilt from a run's events. `CassetteProvider` / `CassetteTools` feed the *real* agent loop with recorded responses and tool results, and check each request's fingerprint against the recording; a mismatch means the code now behaves differently. Fork uses the same classes with a "go live from step N" switch, plus a git snapshot of the workspace taken before every step so files can be restored.

**Spec:** [../../specs/2026-11-30-forkpoint-design.md](../../specs/2026-11-30-forkpoint-design.md) §5.8; tasks M4.1–M4.9 in [../../tasks.md](../../tasks.md)

## Global Constraints
- Replay never calls a model and never executes a tool; tool results always come from the recording.
- One fingerprint function (`fingerprint_request`) is shared by the recorder and the replayer, so they can't drift apart.
- Fingerprints cover messages + tool specs + generation config, over the redacted form.
- Replay is not recorded as a new run; fork is (with `parent_run_id` and `fork_step`).
- Snapshots live in a separate bare git repo per run (`$FORKPOINT_HOME/workspaces/<run-id>.git`), never touching the project's own `.git`.

## Decisions on the original task list
- **M4.3 frozen clock / seed:** not needed. Tools are never re-executed on replay, and current Claude models reject `temperature`, so there is nothing random left in the loop. The wall-clock budget is disabled during replay, and a run that originally stopped on `max_time` is matched against the point where its recording ends.
- **M4.8 real-model fixtures:** no API keys on the dev machine yet. Fixtures are recorded through the real recorder with scripted providers and committed; real-model fixtures can be added with `scripts/record_fixtures.py --live` later. The self-test property (loop changes break replay) is the same.
- **`forkpoint show --step N --files`:** shows the git diff of the workspace for that step.

## Review Focus
1. A run that ended with a provider error → replay raises the same error at the same step and reports identical.
2. A run interrupted mid-step (`max_time`, crash) → replay stops where the recording ends and says so, not "mismatch".
3. Changing how the loop builds messages → strict replay fails with a readable diff naming the step and message.
4. Fork of a `--sandbox none` run, or of a run whose workspace was deleted → clear error, no partial state.
5. Fork switching providers (Claude → OpenAI) → Claude-only blocks (thinking) don't break the new provider.

## Tasks
1. `record/recorder.py`: extract `fingerprint_request()`; `replay/snapshot.py`: `WorkspaceSnapshots(root, git_dir)` with `init`, `snapshot`, `restore_into`, `diff`; recorder takes snapshots before each step and at the end.
2. `replay/cassette.py`: `Cassette.from_events`, `CassetteStep`, `CassetteProvider`, `CassetteTools`, `ReplayMismatchError`, `RecordingEndedError`; `replay/replayer.py`: `replay_events(events, strict) -> ReplayReport`.
3. `replay/fork.py`: `fork_run(store, ref, at, overrides, ...)`.
4. `replay/diff.py`: `diff_runs(a_events, b_events) -> RunDiff`.
5. CLI: `replay RUN [--strict/--lenient]`, `fork RUN --at N [--model] [--prompt FILE] [--policy FILE] [--max-steps]`, `diff A B`, `show --files`.
6. `tests/fixtures/runs/*.jsonl` + `scripts/record_fixtures.py` + strict replay test.
