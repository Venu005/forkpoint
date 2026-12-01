# Replay, fork and diff

**In one sentence:** replay feeds a recording back into the *real* agent loop instead of
calling the model, checking every request against what was recorded; fork replays the
first steps, restores the files to how they were at step N from git snapshots, then
continues live with something changed; diff lines two runs up step by step and shows where
they first went different ways.

Code: `src/forkpoint/replay/` (`cassette.py`, `replayer.py`, `fork.py`, `snapshot.py`,
`diff.py`). User guide: [Replay, fork and diff](../replay.md).

## The idea: record/replay ("cassettes")

Record/replay testing is a well-known pattern (VCR-style "cassettes" for HTTP tests): record
real responses once, then play them back so tests are fast, free and deterministic.
Forkpoint applies it to **agents**. The interesting part is *what gets replayed*:

```mermaid
flowchart LR
    subgraph Recorded["Recorded run"]
        RL["real loop"] --> RP["real Provider<br/>(costs money, non-deterministic)"]
        RL --> RT["real tools<br/>(touch files, run commands)"]
    end
    subgraph Replay["Replay: the SAME loop code"]
        PL["real loop<br/>today's code"] --> CP["CassetteProvider<br/>answers from the recording,<br/>checks every request's hash"]
        PL --> CT["CassetteTools<br/>returns recorded results by call id"]
    end
    Recorded -- "runs/&lt;id&gt;.jsonl" --> Replay
```

The **loop itself is not mocked.** Only its two edges are: the model and the tools. So
replay exercises the code that actually matters: how the loop builds the conversation, the
prompt, the tool specs, the config, compaction decisions and stop logic. **Zero model
calls, zero tool executions,** and the result is deterministic.

## How replay works

### 1. Rebuild a cassette from the events

`Cassette.from_events()` walks the log and rebuilds, for every step: the full message list
(by concatenating `new_messages`, starting over on `reset`), the tools, the config, the
request hash, the recorded response or error, the tool results keyed by call id, and the
snapshot id. Compaction summary calls and the steps they happened before are collected too.

### 2. Run the real loop with cassette edges

```mermaid
sequenceDiagram
    participant L as run_agent (today's code)
    participant CP as CassetteProvider
    participant CT as CassetteTools
    L->>CP: complete(messages, tools, config) for step k
    CP->>CP: fingerprint today's request (same function as the recorder)
    alt hash == recorded hash
        CP-->>L: recorded response for step k
    else strict mode
        CP-->>L: ReplayMismatchError(step k, explanation)
    else lenient mode
        CP->>CP: add a warning, continue
        CP-->>L: recorded response for step k
    end
    L->>CT: execute(call)
    CT-->>L: recorded result for call.id<br/>(a call that isn't in the recording → mismatch)
```

### 3. Explain any mismatch

A hash only says *something* changed. `explain_mismatch()` says *what*, checking in this
order:

1. **generation config** (which keys differ: model, max_tokens, system prompt, effort),
2. **tool specs** (recorded tool names vs replayed ones),
3. **messages** (the first message that differs, as a unified JSON diff).

So a prompt edit shows up as `step 1: generation config differs in: system`, and a change to
how tool results are formatted shows up as a diff of the exact message.

### 4. Compare outcomes

If every request matched, the replay also compares the **stop reason**, **number of steps**
and **final text** with the recording. Result: `identical: 6 steps, 0 model calls`, or
`diverged at step 3`, with the reason.

Two details:

- **Wall-clock limits can't be reproduced**, so replay turns `max_wall_seconds` off. A run
  that was cut short by time, or crashed, counts as "matches the recording up to where it
  ends".
- **Compaction is replayed by decision, not recomputed.** The loop asks a
  `compaction_decider` whether to compact. Replay answers "yes" exactly at the recorded
  steps, then serves the recorded summary response. Token estimates can't drift a replay off
  course.

### Strict vs lenient

| Mode | On a request mismatch | Use it for |
|---|---|---|
| **strict** (default) | stop and report the first difference | regression tests: "did my change alter behavior?" |
| **lenient** (`--lenient`) | warn and keep going with the recorded answers | "show me the whole run, even though the prompt changed" |

## Recorded runs as regression tests

The repo commits a few real run logs in `tests/fixtures/runs/`, and CI replays them
**strictly**. If a code change alters how the loop builds conversations (a reworded prompt,
a reordered tool spec, a different result format), CI fails at the exact step and message
that changed. If the change was intended, you re-record the fixtures
(`scripts/record_fixtures.py`). That script refuses to write a fixture containing your home
path, so personal data can't leak into the public repo.

This is "Forkpoint tests itself with replay": cheap, deterministic tests over real model
behavior.

## Fork: "what if, from step N?"

A fork answers questions like *"would gpt-5.5 have fixed it if it had taken over at
step 3?"* or *"does my new prompt avoid the mistake it made at step 5?"*.

```mermaid
flowchart LR
    subgraph Parent["Parent run (recorded)"]
        P1["step 1"] --> P2["step 2"] --> P3["step 3"] --> P4["step 4"] --> P5["step 5 ✗"]
    end
    subgraph Fork["Fork at step 3 with -m openai:gpt-5.5"]
        F1["step 1<br/>replayed"] --> F2["step 2<br/>replayed"] --> F3["step 3<br/>LIVE, new model"] --> F4["step 4<br/>LIVE"] --> F5["... ✓"]
    end
    P2 -. "same history" .-> F2
    SNAP[("snapshot taken<br/>before step 3")] -. "git reset --hard" .-> F3
```

### What makes it hard: the files

Replaying the conversation is easy. But at step 3 the agent had already **edited files** in
steps 1–2. If the fork's live part runs against the *original* repo, or the *final* state of
the parent's workspace, it sees the wrong files and the experiment is meaningless.
Forkpoint solves this with **per-step git snapshots**.

### Workspace snapshots

```mermaid
flowchart TD
    subgraph Run["During every recorded run"]
        S0["init: bare repo ~/.forkpoint/workspaces/&lt;run-id&gt;.git<br/>+ info/exclude for caches"]
        S1["before step 1: git add --all · commit → id stored in llm.request"]
        S2["before step 2: commit"]
        SN["... and one at the end of the run"]
        S0 --> S1 --> S2 --> SN
    end
```

- It's a **separate bare repository** per run, using `--git-dir` plus `--work-tree`. The
  project's own `.git` is never touched (git skips paths named `.git`), and the project's
  `.gitignore` is respected.
- Caches (`__pycache__`, `.venv`, `node_modules`...) are excluded even if the project has no
  `.gitignore`, so snapshots stay small.
- Git stores identical files once (content-addressed), so 25 snapshots of a mostly unchanged
  repo cost very little.
- Commits use a fixed identity and `--no-verify`, so your git hooks and signing settings
  can't interfere.
- If git isn't installed or a snapshot fails, recording continues **without** snapshots and
  the fork explains why it can't restore files.

The same snapshots power **`show --step N --files`** and the viewer's **Files** button: a
step's changes are `git diff <snapshot before step N> <snapshot before step N+1>` (the
end-of-run snapshot for the last step).

### The fork algorithm

```mermaid
sequenceDiagram
    participant U as forkpoint fork RUN --at 3 -m X
    participant F as fork.py
    participant ST as RunStore
    participant G as WorkspaceSnapshots
    participant RR as run_recorded
    U->>F: resolve_source(store, RUN, 3)
    F->>ST: read events → Cassette
    Note over F: if RUN is itself a fork and 3 < its fork step,<br/>use its parent instead (those steps were only replayed)
    U->>F: plan_fork(cassette, 3, overrides)
    Note over F: check 1 ≤ 3 ≤ steps · apply model / prompt / policy / max_steps
    U->>F: restore_workspace(plan)
    F->>F: copy the parent's workspace to a new sandbox folder
    F->>G: git reset --hard <snapshot before step 3> + git clean -d --force
    U->>RR: run_fork(plan): CassetteProvider(verify=False, live=new provider, live_from=3)
    RR->>RR: steps 1–2: recorded answers, no tools run
    RR->>RR: steps 3+: real model, real tools, in the restored workspace
    RR-->>U: new run id, recorded with parent_run_id and fork_step = 3
```

Key details to be able to explain:

- **`verify=False` for the replayed part.** The fork may change the prompt or the model,
  so the early requests are *expected* to differ. Fork replays the *answers*, it doesn't
  check the requests.
- **The hand-over is one integer.** `CassetteProvider` and `CassetteTools` check
  `step >= live_from`. Before it, they serve the recording. From it on, they delegate to the
  live provider and the live, policy-guarded tools.
- **A fork is a normal recorded run**, with `parent_run_id` and `fork_step` in `run.start`
  and the SQLite row. So you can replay a fork, fork a fork, and diff a fork against its
  parent. The viewer shows "Fork of X at step N" with a compare link, and lists a run's forks.
- **Forking a fork before its fork point** resolves to the parent: those steps were only
  replayed, so the parent holds the real snapshots for them.
- **Runs that can't be restored** say so: `--sandbox none` (worked in place, no copy), no
  snapshots (git missing), or a deleted sandbox folder.

## Diff: where did two runs go different ways?

`diff_runs(a, b)` rebuilds both cassettes and **aligns them by step number**. For each step
it builds a comparable `StepAction`:

```text
StepAction(
  calls  = (("read_file", '{"path":"calc.py"}'), ...)   # name + canonical JSON arguments
  text   = "the model's text"
  errors = 1                                             # error results in this step
  failed = False                                         # the model call itself failed
)
```

Two steps are "the same" when they made the same tool calls with the same arguments (JSON
with sorted keys, so argument order doesn't matter), wrote the same text, and both
succeeded or both failed. The **first divergence** is the first step that differs. The diff
also shows both outcomes (stop reason, steps, tokens, cost, time) and the relationship, for
example "b is a fork of the other at step 3".

```text
step 1  =  read_file(calc.py)
step 2  =  run_shell(pytest -q)            [1 error result]
step 3  ≠  a: edit_file(... "a - b" → "a + b")
           b: edit_file(... "a - b" → "abs(a + b)")    ← first divergence
```

Aligning by step number is deliberately simple. After a fork the runs share a prefix, so
step alignment is exactly right for the main use case (parent vs fork). For two unrelated
runs, a sequence-alignment algorithm could match similar steps that happen at different
times. That's a possible extension, not needed for the fork workflow.

## Check your understanding

1. In replay, what's mocked and what isn't, and why does that make replay a useful test?
2. Why is the hash compared first, and how does `explain_mismatch` narrow it down?
3. Why does replay repeat recorded compaction decisions instead of recomputing them?
4. Why does a fork need file snapshots, and why per step?
5. Why does fork set `verify=False`?
6. What makes two steps "the same" in a diff?
