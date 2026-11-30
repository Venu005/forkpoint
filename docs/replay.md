# Replay, fork and diff

## Replay

```bash
forkpoint replay RUN            # strict (default)
forkpoint replay RUN --lenient  # warn on drift instead of failing
```

Replay runs the **real agent loop** again, but every model response and every tool
result comes from the recording. No model is called and no tool is executed, so it costs
nothing and changes nothing.

At each step the loop builds a request (messages + tool specs + generation settings).
Replay fingerprints it with the same function the recorder used and compares it with the
recorded fingerprint:

- **Same fingerprint**: the code built exactly the conversation it built originally.
- **Different fingerprint**: something in the code changed how conversations are built.
  Strict mode stops and prints what differs: the generation setting that changed, the
  tool list, or the first differing message as a unified diff.

At the end, the outcome (stop reason, step count, final text) is compared too.

### How the fingerprint works

`fingerprint_request()` in `forkpoint/record/recorder.py` is the single definition used by
both sides:

1. Messages are converted to JSON and **redacted** (secrets become `[REDACTED]`, the home
   directory becomes `~`).
2. Tool specs and generation settings are converted to JSON.
3. The SHA-256 of the canonical JSON (sorted keys, no whitespace) of all three is the
   fingerprint.

Hashing the redacted form matters. The log only contains redacted text, so replayed
conversations are built from redacted text, and both sides must hash the same thing.

### Runs that ended early

A run stopped by its wall-clock limit or by a crash ends mid-step. Replay runs until the
recording runs out and reports *"matches the recording up to where it ends"*. A run that
ended with a model error replays the same error at the same step.

### Forkpoint tests itself this way

`tests/fixtures/runs/*.jsonl` are runs recorded through the real recorder. CI replays them
strictly (`tests/replay/test_fixtures.py`). Reversing the order of tool results in the
loop, for example, fails the parallel-calls fixture with *"message 2 differs"*. When a
change is intended, re-record with `uv run python scripts/record_fixtures.py` (add
`--live` to also record with real Claude).

## Fork

```bash
forkpoint fork RUN --at 3 --model openai:gpt-example
forkpoint fork RUN --at 3 --prompt new_prompt.md --policy strict.yaml --max-steps 40
```

Steps before `--at` are replayed from the recording. From step `--at` on, the run is
live, using the changed settings. The fork is recorded as a new run with `parent_run_id`
and `fork_step`.

**Files.** In `workdir` and `docker` sandboxes the recorder commits the workspace to a
separate bare git repository (`$FORKPOINT_HOME/workspaces/<run-id>.git`) before every step
and at the end. A fork copies the original workspace and resets it to the snapshot taken
just before step `--at`, so the live part sees exactly the files the original run saw.
The project's own `.git` is never touched. Caches (`__pycache__`, `.venv`, build output...)
are excluded from snapshots. `forkpoint show RUN --step N --files` shows a step's file changes.

## Diff

```bash
forkpoint diff RUN_A RUN_B
```

Aligns two runs by step and compares what the model did: tool calls (names and arguments)
and reply text. It marks the first step where they differ, and compares the outcomes
(result, steps, tokens, cost, time). It also notes when one run is a fork of the other.

## Known limits

- **Wall-clock time isn't replayed.** The limit is disabled during replay, and runs cut
  short by it match up to where the recording ends.
- **Forking needs a sandbox.** Runs with `--sandbox none` worked in place, so their files
  can't be restored. A run's workspace folder must still exist to fork it.
- **Forks of forks.** A fork only replays its early steps, so their files never changed.
  Forking a fork *before* its own fork point automatically forks the parent instead.
- **Concurrent forks of the same run** share its snapshot repository; run them one at a
  time.
- **No retry events.** The official SDKs retry inside one call, so only the final outcome
  is recorded and replayed.
