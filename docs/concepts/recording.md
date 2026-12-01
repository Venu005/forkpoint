# Recording and the event log

**In one sentence:** every run is written as an append-only log of typed events (event
sourcing), produced by wrappers around the provider and the tools, redacted before it
touches disk, with a hash of every model request so a later replay can prove it sent
exactly the same thing.

Code: `src/forkpoint/record/` (`events.py`, `recorder.py`, `redact.py`, `store.py`).
Exact field list: [Trace format](../trace-format.md).

## Event sourcing in one minute

There are two ways to store "what happened":

- **State:** save the final result (the answer, the final files).
- **Events:** save every change, in order. The state can always be rebuilt by replaying
  the events, and you also keep the *history*.

Forkpoint stores events. That's what makes everything else possible: replay rebuilds the
conversation from them, the viewer draws the timeline from them, OpenTelemetry spans are
built from them, and diff compares two event logs.

## The recorder is a wrapper, not a feature of the loop

```mermaid
flowchart LR
    LOOP["Agent loop<br/>(knows nothing about recording)"]
    subgraph Recorder
        RP["RecordingProvider<br/>implements Provider"]
        RT["RecordingTools<br/>implements ToolExecutor"]
        OBS["_RecordingObserver<br/>on_compaction"]
        LIS["gate listener<br/>on_gate_record"]
    end
    LOOP -->|complete| RP --> PROV["real Provider"]
    LOOP -->|execute| RT --> GATE["GuardedTools"] --> REG["ToolRegistry"]
    LOOP -.->|hooks| OBS
    GATE -.->|every decision| LIS
    RP & RT & OBS & LIS --> EMIT["emit(): redact → Event → append + flush"]
    EMIT --> FILE[("runs/&lt;id&gt;.jsonl")]
```

`run_recorded()` builds this: it creates the run in the store, writes `run.start`, wraps
the provider and tools, attaches the gate listener, runs the **unchanged** `run_agent`, and
writes `run.end`. If anything unexpected happens (a bug, Ctrl-C), it writes an `error` event
and a `run.end` with `crashed`, then re-raises.

Why wrap instead of adding `if recording:` checks inside the loop?

- The loop stays small and testable on its own.
- Replay can swap in a *different* wrapper (the cassette) through the same interfaces.
- The recording can't change the run's behavior: it only observes what passes through.

## Anatomy of a run log

```mermaid
flowchart TD
    S["#1 run.start (step 0)<br/>task, config, policy, version, workspace"]
    Q1["#2 llm.request (step 1)<br/>new_messages, request_hash, tools, snapshot"]
    R1["#3 llm.response<br/>2 tool calls, usage"]
    C1["#4 tool.call read_file"]
    D1["#5 policy.decision allow"]
    T1["#6 tool.result"]
    C2["#7 tool.call run_shell"]
    D2["#8 policy.decision ask → yes"]
    T2["#9 tool.result exit code 1"]
    Q2["#10 llm.request (step 2)<br/>only the NEW messages"]
    R2["#11 llm.response final answer"]
    E["#12 run.end<br/>stop_reason, usage, cost, final snapshot"]
    S --> Q1
    Q1 -. parent .- R1
    R1 -. parent .- C1
    C1 -. parent .- D1
    C1 -. parent .- T1
    R1 -. parent .- C2
    C2 -. parent .- D2
    C2 -. parent .- T2
    T2 --> Q2
    Q2 -. parent .- R2
    R2 --> E
```

Every event has the same envelope: `run_id`, `seq` (1, 2, 3...), `step`, `ts`, `type`,
`parent_seq` and `payload`. **`parent_seq` links cause and effect**: a result points to its
call, a call to the response that asked for it, a response to its request. Viewers and the
OTel exporter use these links to build a tree.

## Storing requests efficiently

A naive log would store the whole conversation with every request: step 50 resends steps
1–49, so storage grows **quadratically**. The recorder stores only what's **new** since the
last request:

```mermaid
flowchart LR
    A["step 1 request<br/>[task]"] -->|"new_messages = [task]"| L1["log"]
    B["step 2 request<br/>[task, asst1, results1]"] -->|"new_messages = [asst1, results1]"| L2["log"]
    C["step 3 request<br/>[task, asst1, results1, asst2, results2]"] -->|"new_messages = [asst2, results2]"| L3["log"]
    D["after compaction<br/>[task + summary, kept turns]"] -->|"reset: true<br/>new_messages = full list"| L4["log"]
```

To know whether a request only **appended** to the previous one, the recorder keeps a hash
of what it last sent and compares it with the start of the new request. If the history was
**replaced** (compaction rewrites older turns), the request is stored in full with
`reset: true`. Tool definitions are stored only when they change (`tools_hash`). The log
stays linear in size, and replay can always rebuild the full conversation.

## Request fingerprints: "is this the same request?"

```python
def fingerprint_request(messages, tools, config, redactor) -> Fingerprint:
    redacted = redactor.redact([m.model_dump(mode="json") for m in messages])
    request_hash = content_hash({"messages": redacted, "tools": tool_specs, "config": generation})
```

- `content_hash` is SHA-256 of **canonical JSON** (sorted keys, no extra whitespace), so
  the same data always produces the same hash, whatever the dict order.
- The hash is computed over the **redacted** form, because that's all a replay will ever
  see. If it were computed over the raw form, a replay could never match it.
- It's **the one definition** of "the same request", shared by the recorder and the
  replayer. If they used two definitions, they'd drift apart.

That hash is what turns a recording into a **regression test**: replay rebuilds the request
with today's code, hashes it, and compares it with the recorded hash. See
[Replay, fork and diff](replay-fork-diff.md).

## Redaction: secrets never reach the disk

Every payload goes through `Redactor.redact()` **before** it's written:

```mermaid
flowchart LR
    P["event payload"] --> K["1 · exact secret values<br/>every env var named *KEY*, *TOKEN*,<br/>*SECRET*, *PASSWORD* (≥ 8 chars),<br/>longest first"]
    K --> PAT["2 · known formats<br/>sk-ant-…, sk-…, ghp_…, github_pat_…,<br/>AKIA…, xox…-, PRIVATE KEY blocks"]
    PAT --> H["3 · replacements<br/>/Users/you → ~"]
    H --> OUT["[REDACTED] · safe to share"]
```

- **Longest first** so a secret that contains another is replaced whole, not left
  half-visible.
- **The home folder becomes `~`,** so a shared trace doesn't reveal your username. Readers
  must expand `~` back when they use a recorded path (`local_path()`). Forgetting this once
  caused a real bug: "workspace no longer exists" when forking. That's why there's now one
  helper for it.
- Patterns are **idempotent** (redacting twice gives the same result), which is why the
  replayer can run a redactor over already-redacted data and still get matching hashes.

## The run store: SQLite plus JSONL

```mermaid
flowchart LR
    subgraph home["~/.forkpoint"]
        DB[("runs.db (SQLite, WAL mode)<br/>one row per run: id, task, model, status,<br/>steps, tokens, cost, duration, parent_run_id, fork_step")]
        J[("runs/&lt;id&gt;.jsonl<br/>the full event log: source of truth")]
        G[("workspaces/&lt;id&gt;.git<br/>file snapshots per step")]
        SB["sandboxes/<br/>workspace copies"]
        EV["evals/<br/>eval reports"]
    end
```

Why two formats?

| | SQLite `runs` table | JSONL event log |
|---|---|---|
| Good at | listing, filtering, sorting (`forkpoint runs`, the viewer's runs page) | append-only writes, streaming, exact history |
| Holds | a summary row per run | every event |
| On a crash | row stays `running` | everything up to the crash; a cut-off last line is skipped on read |

- **Append and flush every event** means a crash or Ctrl-C still leaves a readable log.
- **WAL mode** lets the viewer read while a run is writing.
- **Run ids** look like `20261130-081500-a1b2c3`: they sort by time and are readable. You
  can refer to a run by its full id, a prefix, the 6-character suffix, or `last`. Ambiguous
  references are refused with a list of matches.

## Check your understanding

1. What's the difference between storing state and storing events, and what does each make
   possible?
2. Why is the recorder a wrapper rather than code inside the loop?
3. How does the recorder keep log size linear, and what does `reset: true` mean?
4. Why is the request hash computed over the redacted request?
5. Why are secrets replaced longest-first?
6. Why keep both SQLite and JSONL instead of one of them?
